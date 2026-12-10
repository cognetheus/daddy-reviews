"""M09A.2 review scopes: working, staged, branch and repository snapshots.

Every mode yields immutable source plus a patch generated from the same bytes.
Native agents read the snapshot, never the live checkout.
"""
import hashlib
import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from daddy_reviews.cli import main
from daddy_reviews.diff import DiffError, parse_diff

BUG = "def committed_only():\n    try:\n        raise ValueError()\n    except Exception:\n        pass\n"
UNTRACKED_BUG = BUG.replace('committed_only', 'untracked_only')
PLUGIN = Path(__file__).resolve().parent.parent


def git(root, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
    return subprocess.run(
        ['git', '-C', str(root), '-c', 'core.hooksPath=/dev/null',
         '-c', 'commit.gpgsign=false', '-c', 'user.name=Scope fixture',
         '-c', 'user.email=fixture@example.invalid', *args],
        env=env, check=True, capture_output=True, text=True, timeout=15,
    ).stdout.strip()


@pytest.fixture
def repository(tmp_path):
    root = tmp_path / 'repo'
    root.mkdir()
    git(root, 'init', '-q')
    (root / 'keep.py').write_text('def keep():\n    return 1\n')
    (root / 'gone.py').write_text('def gone():\n    return 2\n')
    (root / '.gitignore').write_text('ignored.py\nbuild/\n')
    git(root, 'add', '.')
    git(root, 'commit', '-qm', 'test: base')
    return root


def repository_state(root):
    objects = sorted(str(p.relative_to(root / '.git' / 'objects'))
                     for p in (root / '.git' / 'objects').rglob('*') if p.is_file())
    index = hashlib.sha256((root / '.git' / 'index').read_bytes()).hexdigest()
    return objects, index, git(root, 'status', '--porcelain=v1', '--untracked-files=all')


def changed(patch):
    return {(item.old_path, item.new_path, item.status) for item in parse_diff(patch)}


def test_working_scope_includes_tracked_untracked_and_deleted(repository):
    from daddy_reviews.review_scope import review_scope
    (repository / 'keep.py').write_text(BUG)
    (repository / 'new.py').write_text(UNTRACKED_BUG)
    (repository / 'gone.py').unlink()
    (repository / 'ignored.py').write_text('SECRET = 1\n')
    (repository / 'build').mkdir()
    (repository / 'build' / 'out.py').write_text('generated = 1\n')
    before = repository_state(repository)
    with review_scope(repository, 'working') as (source, patch, provenance):
        assert (source / 'keep.py').read_text() == BUG
        assert (source / 'new.py').read_text() == UNTRACKED_BUG
        assert not (source / 'gone.py').exists()
        assert not (source / 'ignored.py').exists() and not (source / 'build').exists()
        assert changed(patch) == {('keep.py', 'keep.py', 'modified'), ('', 'new.py', 'added'),
                                  ('gone.py', '', 'deleted')}
        assert provenance['mode'] == 'working'
        assert provenance['source_kind'] == 'working_tree_capture'
        assert provenance['untracked_files'] == ['new.py']
        assert provenance['coverage'] == 'complete'
        assert provenance['head_commit'] == git(repository, 'rev-parse', 'HEAD')
    assert repository_state(repository) == before


def test_working_scope_review_reports_untracked_findings(repository):
    from daddy_reviews.review import review_scope
    (repository / 'new.py').write_text(UNTRACKED_BUG)
    result = review_scope(repository, 'working')
    assert [row['path'] for row in result['findings']] == ['new.py']
    assert result['scope'] == 'working_changes_plus_bounded_snapshot_context'
    assert result['provenance']['mode'] == 'working'


def test_working_scope_excludes_symlinks_without_reading_target(repository):
    from daddy_reviews.review_scope import review_scope
    (repository / 'link.py').symlink_to('/etc/passwd')
    with review_scope(repository, 'working') as (source, patch, provenance):
        assert not (source / 'link.py').exists()
        assert 'root:' not in patch
        assert {'path': 'link.py', 'reason': 'symlink'} in provenance['excluded_files']
        assert provenance['coverage'] == 'partial'


def test_working_scope_without_commits_reviews_all_files(tmp_path):
    from daddy_reviews.review_scope import review_scope
    git(tmp_path, 'init', '-q')
    (tmp_path / 'app.py').write_text(BUG)
    with review_scope(tmp_path, 'working') as (source, patch, provenance):
        assert changed(patch) == {('', 'app.py', 'added')}
        assert provenance['head_commit'] is None
        assert (source / 'app.py').read_text() == BUG


def test_working_scope_records_executable_mode_changes(repository):
    from daddy_reviews.review_scope import review_scope
    path = repository / 'keep.py'
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    with review_scope(repository, 'working') as (_, patch, _):
        assert 'new mode 100755' in patch


def test_staged_scope_uses_index_bytes_not_worktree(repository):
    from daddy_reviews.review_scope import review_scope
    (repository / 'keep.py').write_text(BUG)
    git(repository, 'add', 'keep.py')
    (repository / 'keep.py').write_text('def working_only():\n    return 0\n')
    (repository / 'untracked.py').write_text(UNTRACKED_BUG)
    before = repository_state(repository)
    with review_scope(repository, 'staged') as (source, patch, provenance):
        assert (source / 'keep.py').read_text() == BUG
        assert not (source / 'untracked.py').exists()
        assert changed(patch) == {('keep.py', 'keep.py', 'modified')}
        assert 'working_only' not in patch
        assert provenance['source_kind'] == 'git_index_objects'
    assert repository_state(repository) == before


def test_staged_scope_excludes_unmerged_entries(repository):
    from daddy_reviews.review_scope import review_scope
    git(repository, 'checkout', '-q', '-b', 'other')
    (repository / 'keep.py').write_text('def keep():\n    return 3\n')
    git(repository, 'commit', '-qam', 'test: other')
    git(repository, 'checkout', '-q', '-')
    (repository / 'keep.py').write_text('def keep():\n    return 4\n')
    git(repository, 'commit', '-qam', 'test: main')
    env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
    subprocess.run(['git', '-C', str(repository), '-c', 'user.name=x', '-c', 'user.email=x@x.invalid',
                    'merge', '-q', 'other'], env=env, capture_output=True, timeout=15)
    with review_scope(repository, 'staged') as (_, _, provenance):
        assert {'path': 'keep.py', 'reason': 'unmerged'} in provenance['excluded_files']
        assert provenance['coverage'] == 'partial'


def test_branch_scope_ignores_dirty_checkout(repository):
    from daddy_reviews.review_scope import review_scope
    base = git(repository, 'rev-parse', 'HEAD')
    (repository / 'app.py').write_text(BUG)
    git(repository, 'add', '.')
    git(repository, 'commit', '-qm', 'test: change')
    (repository / 'app.py').write_text('def dirty():\n    return 0\n')
    with review_scope(repository, 'branch', base=base) as (source, patch, provenance):
        assert (source / 'app.py').read_text() == BUG
        assert provenance['source_kind'] == 'git_commit_objects'
        assert provenance['mode'] == 'branch'


def test_branch_scope_requires_explicit_base(repository):
    from daddy_reviews.review_scope import review_scope
    with pytest.raises(DiffError, match='explicit base'):
        with review_scope(repository, 'branch'):
            pytest.fail('Implicit base reached review')


def test_repository_scope_on_clean_checkout(repository):
    from daddy_reviews.review_scope import review_scope
    with review_scope(repository, 'repo') as (source, patch, provenance):
        assert patch == ''
        assert sorted(p.name for p in source.iterdir()) == ['.gitignore', 'gone.py', 'keep.py']
        assert provenance['mode'] == 'repo'
        assert provenance['coverage'] == 'complete'


def test_repository_scope_supports_more_than_two_thousand_files(repository):
    from daddy_reviews.review_scope import review_scope
    package = repository / 'pkg'
    package.mkdir()
    for index in range(2500):
        (package / f'm{index}.py').write_text(f'VALUE = {index}\n')
    git(repository, 'add', '.')
    git(repository, 'commit', '-qm', 'test: large tree')
    with review_scope(repository, 'repo') as (source, _, provenance):
        assert len(provenance['files']) == 2503
        assert (source / 'pkg' / 'm2499.py').read_text() == 'VALUE = 2499\n'


def test_unknown_mode_is_rejected(repository):
    from daddy_reviews.review_scope import review_scope
    with pytest.raises(DiffError, match='mode'):
        with review_scope(repository, 'everything'):
            pytest.fail('Unknown mode reached review')


def test_persistent_snapshot_is_read_only_verified_and_released(repository, tmp_path):
    from daddy_reviews.review_scope import materialize_scope, release_scope, verify_scope
    (repository / 'new.py').write_text(UNTRACKED_BUG)
    before = repository_state(repository)
    scope = materialize_scope(repository, 'working', parent=tmp_path / 'scopes')
    directory = Path(scope['scope_dir'])
    source = Path(scope['source_root'])
    assert source == directory / 'source'
    assert stat.S_IMODE(directory.stat().st_mode) == 0o700
    assert not os.access(source / 'new.py', os.W_OK)
    assert (directory / 'review.patch').read_text() == scope['patch']
    assert json.loads((directory / 'scope.json').read_text())['provenance'] == scope['provenance']
    assert verify_scope(directory)['verified'] is True
    target = source / 'new.py'
    source.chmod(0o700)
    target.chmod(0o600)
    target.write_text('tampered = 1\n')
    (source / 'extra.py').write_text('x = 1\n')
    result = verify_scope(directory)
    assert result['verified'] is False
    assert result['modified'] == ['new.py'] and result['added'] == ['extra.py']
    release_scope(directory)
    assert not directory.exists()
    assert repository_state(repository) == before


def test_persistent_snapshot_refuses_destination_inside_worktree(repository):
    from daddy_reviews.review_scope import materialize_scope
    with pytest.raises(DiffError, match='outside the working tree'):
        materialize_scope(repository, 'working', parent=repository / 'scopes')


def test_persistent_snapshot_git_dir_location(repository):
    from daddy_reviews.review_scope import materialize_scope, release_scope
    scope = materialize_scope(repository, 'repo', location='git-dir')
    directory = Path(scope['scope_dir'])
    assert directory.is_relative_to((repository / '.git').resolve())
    assert git(repository, 'status', '--porcelain=v1', '--untracked-files=all') == ''
    release_scope(directory)
    assert not directory.exists()


def test_release_refuses_unrecognized_directories(tmp_path):
    from daddy_reviews.review_scope import release_scope
    (tmp_path / 'precious').mkdir()
    (tmp_path / 'precious' / 'data.txt').write_text('keep')
    with pytest.raises(DiffError, match='not a Daddy Reviews scope'):
        release_scope(tmp_path / 'precious')
    assert (tmp_path / 'precious' / 'data.txt').exists()


def test_cli_scope_lifecycle(repository, tmp_path, capsys):
    (repository / 'new.py').write_text(UNTRACKED_BUG)
    main(['scope', '--root', str(repository), '--mode', 'working', '--scope-parent', str(tmp_path / 's')])
    scope = json.loads(capsys.readouterr().out)
    assert 'patch' not in scope
    assert scope['provenance']['untracked_files'] == ['new.py']
    main(['scope-verify', '--scope-dir', scope['scope_dir']])
    assert json.loads(capsys.readouterr().out)['verified'] is True
    main(['review', '--scope-dir', scope['scope_dir']])
    review = json.loads(capsys.readouterr().out)
    assert [row['path'] for row in review['findings']] == ['new.py']
    assert review['provenance']['snapshot_id'] == scope['provenance']['snapshot_id']
    main(['scope-release', '--scope-dir', scope['scope_dir']])
    assert not Path(scope['scope_dir']).exists()


def test_cli_scope_verify_fails_on_tamper(repository, tmp_path, capsys):
    main(['scope', '--root', str(repository), '--mode', 'repo', '--scope-parent', str(tmp_path / 's')])
    scope = json.loads(capsys.readouterr().out)
    target = Path(scope['source_root']) / 'keep.py'
    target.chmod(0o600)
    target.write_text('changed = 1\n')
    with pytest.raises(SystemExit) as exit_info:
        main(['scope-verify', '--scope-dir', scope['scope_dir']])
    assert exit_info.value.code == 2


def bridge(*args):
    process = subprocess.run([sys.executable, '-I', str(PLUGIN / 'scripts' / 'claude_review.py'), *args],
                             capture_output=True, text=True, timeout=60,
                             env={k: v for k, v in os.environ.items() if not k.startswith('GIT_')})
    return process.returncode, json.loads(process.stdout)


def test_bridge_branch_scope_reviews_dirty_checkout(repository):
    base = git(repository, 'rev-parse', 'HEAD')
    (repository / 'app.py').write_text(BUG)
    git(repository, 'add', '.')
    git(repository, 'commit', '-qm', 'test: change')
    (repository / 'app.py').write_text('def dirty():\n    return 0\n')
    code, result = bridge('--root', str(repository), '--scope', 'branch', '--base', base)
    assert code == 0, result
    assert result['status'] == 'evidence_generated'
    assert result['review']['provenance']['source_kind'] == 'git_commit_objects'
    assert len(result['review']['findings']) == 1


def test_bridge_working_scope_includes_untracked(repository):
    (repository / 'new.py').write_text(UNTRACKED_BUG)
    code, result = bridge('--root', str(repository), '--scope', 'working')
    assert code == 0, result
    assert [row['path'] for row in result['review']['findings']] == ['new.py']


def test_bridge_clean_checkout_is_not_a_clean_verdict(repository):
    code, result = bridge('--root', str(repository), '--scope', 'working')
    assert code == 2
    assert result['status'] == 'no_changes'
    assert 'repo' in result['notice']


def test_bridge_materialize_round_trip(repository):
    (repository / 'new.py').write_text(UNTRACKED_BUG)
    code, result = bridge('--root', str(repository), '--scope', 'working', '--materialize')
    assert code == 0, result
    snapshot = result['snapshot']
    source = Path(snapshot['source_root'])
    assert source.is_relative_to((repository / '.git').resolve())
    assert (source / 'new.py').read_text() == UNTRACKED_BUG
    assert Path(snapshot['patch_file']).read_text().startswith('diff --git')
    assert git(repository, 'status', '--porcelain=v1', '--untracked-files=all') == '?? new.py'
    cli = [sys.executable, '-I', str(PLUGIN / 'scripts' / 'daddy_cli.py')]
    verified = subprocess.run([*cli, 'scope-verify', '--scope-dir', snapshot['scope_dir']],
                              capture_output=True, text=True, timeout=60)
    assert verified.returncode == 0 and json.loads(verified.stdout)['verified'] is True
    released = subprocess.run([*cli, 'scope-release', '--scope-dir', snapshot['scope_dir']],
                              capture_output=True, text=True, timeout=60)
    assert released.returncode == 0
    assert not Path(snapshot['scope_dir']).exists()


@pytest.mark.parametrize('name', ['.env', '.env.production', 'deploy/server.key', 'certs/tls.pem',
                                  'id_ed25519', '.netrc', '.npmrc', 'keystore.jks'])
def test_secret_candidates_are_never_materialized(repository, name):
    from daddy_reviews.review_scope import review_scope
    path = repository / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('TOKEN=super-secret-value\n')
    (repository / '.env.example').write_text('TOKEN=\n')
    with review_scope(repository, 'working') as (source, patch, provenance):
        assert not (source / name).exists()
        assert 'super-secret-value' not in patch
        assert {'path': name, 'reason': 'secret_candidate'} in provenance['excluded_files']
        assert any(row['new_path'] == name and row['reason'] == 'secret_candidate'
                   for row in provenance['excluded_changes'])
        assert (source / '.env.example').exists()


def test_committed_secret_candidates_are_disclosed_not_read(repository):
    from daddy_reviews.review_scope import review_scope
    base = git(repository, 'rev-parse', 'HEAD')
    (repository / 'deploy').mkdir()
    (repository / 'deploy' / 'server.key').write_text('-----BEGIN PRIVATE KEY-----\nabc\n')
    git(repository, 'add', '-f', '.')
    git(repository, 'commit', '-qm', 'test: committed key')
    with review_scope(repository, 'branch', base=base) as (source, patch, provenance):
        assert 'PRIVATE KEY' not in patch
        assert not (source / 'deploy' / 'server.key').exists()
        assert {'old_path': '', 'new_path': 'deploy/server.key', 'status': 'added',
                'reason': 'secret_candidate'} in provenance['excluded_changes']


# --- Slice A adversarial-review regressions (wf_4a894aaa-ab5) ---------------

KEY = '-----BEGIN OPENSSH PRIVATE KEY-----\nsecret-key-material\n-----END OPENSSH PRIVATE KEY-----\n'


def commit_all(root, message='test: fixture'):
    git(root, 'add', '-A', '-f')
    git(root, 'commit', '-qm', message)
    return git(root, 'rev-parse', 'HEAD')


@pytest.mark.parametrize('mode', ['branch', 'working', 'staged'])
def test_deleted_and_renamed_away_secrets_never_enter_the_patch(repository, mode):
    from daddy_reviews.review_scope import review_scope
    (repository / '.env').write_text('TOKEN=deleted-secret\n')
    (repository / 'id_rsa').write_text('renamed-secret\n')
    base = commit_all(repository)
    (repository / '.env').unlink()
    (repository / 'id_rsa').rename(repository / 'notes.md')
    (repository / 'notes.md').write_text('harmless\n')
    if mode == 'branch':
        commit_all(repository)
    elif mode == 'staged':
        git(repository, 'add', '-A')
    with review_scope(repository, mode, base=base if mode == 'branch' else None) as (_, patch, provenance):
        assert 'deleted-secret' not in patch and 'renamed-secret' not in patch
        assert provenance['coverage'] == 'partial'
        reasons = {(row['old_path'], row['reason']) for row in provenance['excluded_changes']}
        assert ('.env', 'secret_candidate') in reasons and ('id_rsa', 'secret_candidate') in reasons


@pytest.mark.parametrize('name', ['id_ed25519_sk', 'id_ecdsa_sk', 'id_rsa_github', '.envrc',
                                  '.aws/credentials', 'prod.tfvars', '.env-prod', '.env_local'])
def test_extended_secret_names_are_withheld(repository, name):
    from daddy_reviews.review_scope import review_scope
    path = repository / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('value = "extended-secret"\n')
    (repository / 'id_rsa_github.pub').write_text('ssh-ed25519 AAAA public\n')
    with review_scope(repository, 'working') as (source, patch, provenance):
        assert 'extended-secret' not in patch and not (source / name).exists()
        assert {'path': name, 'reason': 'secret_candidate'} in provenance['excluded_files']
        assert (source / 'id_rsa_github.pub').exists()


@pytest.mark.parametrize('mode', ['branch', 'working'])
def test_private_key_content_is_withheld_whatever_the_name(repository, mode):
    from daddy_reviews.review_scope import review_scope
    base = git(repository, 'rev-parse', 'HEAD')
    (repository / 'notes.txt').write_text(KEY)
    if mode == 'branch':
        commit_all(repository)
    with review_scope(repository, mode, base=base if mode == 'branch' else None) as (source, patch, provenance):
        assert 'secret-key-material' not in patch and not (source / 'notes.txt').exists()
        assert {'path': 'notes.txt', 'reason': 'secret_candidate'} in provenance['excluded_files']


def test_working_capture_never_follows_symlinked_parent_directories(repository, tmp_path):
    from daddy_reviews.review_scope import review_scope
    (repository / 'pkg').mkdir()
    (repository / 'pkg' / 'mod.py').write_text('inside = 1\n')
    commit_all(repository)
    outside = tmp_path / 'outside'
    outside.mkdir()
    (outside / 'mod.py').write_text('OUTSIDE_BYTES = 1\n')
    (repository / 'pkg' / 'mod.py').unlink()
    (repository / 'pkg').rmdir()
    (repository / 'pkg').symlink_to(outside)
    with review_scope(repository, 'working') as (source, patch, provenance):
        assert 'OUTSIDE_BYTES' not in patch
        assert not (source / 'pkg' / 'mod.py').exists()
        assert ('pkg/mod.py', '', 'deleted') in changed(patch)
        assert {'path': 'pkg', 'reason': 'symlink'} in provenance['excluded_files']


def test_tracked_directory_replaced_by_file_is_captured(repository):
    from daddy_reviews.review_scope import review_scope
    (repository / 'pkg').mkdir()
    (repository / 'pkg' / 'mod.py').write_text('inside = 1\n')
    commit_all(repository)
    (repository / 'pkg' / 'mod.py').unlink()
    (repository / 'pkg').rmdir()
    (repository / 'pkg').write_text('now_a_file = 1\n')
    with review_scope(repository, 'working') as (source, patch, _):
        assert {('pkg/mod.py', '', 'deleted'), ('', 'pkg', 'added')} <= changed(patch)
        assert (source / 'pkg').read_text() == 'now_a_file = 1\n'


def test_tracked_file_replaced_by_directory_is_not_a_gitlink(repository):
    from daddy_reviews.review_scope import review_scope
    (repository / 'keep.py').unlink()
    (repository / 'keep.py').mkdir()
    (repository / 'keep.py' / 'inner.py').write_text('inner = 1\n')
    with review_scope(repository, 'working') as (source, patch, provenance):
        assert {('keep.py', '', 'deleted'), ('', 'keep.py/inner.py', 'added')} <= changed(patch)
        assert not any(row['reason'] == 'gitlink' for row in provenance['excluded_files'])


def test_symlink_that_disappears_during_capture_is_disclosed(repository, monkeypatch):
    from daddy_reviews import review_scope as scopes
    (repository / 'link.py').symlink_to('keep.py')
    original = os.readlink

    def vanished(path, *args, **kwargs):
        if os.fsdecode(path).endswith('link.py'):
            raise FileNotFoundError(path)
        return original(path, *args, **kwargs)
    monkeypatch.setattr(scopes.os, 'readlink', vanished)
    with scopes.review_scope(repository, 'working') as (_, _, provenance):
        assert {'path': 'link.py', 'reason': 'changed_during_capture'} in provenance['excluded_files']


def test_sparse_checkout_entries_are_not_reported_deleted(repository):
    from daddy_reviews.review_scope import review_scope
    (repository / 'docs').mkdir()
    (repository / 'docs' / 'guide.py').write_text('guide = 1\n')
    commit_all(repository)
    git(repository, 'sparse-checkout', 'set', '--no-cone', '/keep.py', '/gone.py', '/.gitignore')
    assert not (repository / 'docs' / 'guide.py').exists()
    with review_scope(repository, 'working') as (source, patch, provenance):
        assert patch == ''
        assert (source / 'docs' / 'guide.py').read_text() == 'guide = 1\n'
        assert provenance['coverage'] == 'complete'


def test_checkout_line_endings_and_file_mode_are_not_changes(repository):
    from daddy_reviews.review_scope import review_scope
    git(repository, 'config', 'core.fileMode', 'false')
    (repository / 'keep.py').write_bytes(b'def keep():\r\n    return 1\r\n')
    path = repository / 'gone.py'
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    with review_scope(repository, 'working') as (source, patch, _):
        assert patch == ''
        assert (source / 'keep.py').read_bytes() == b'def keep():\n    return 1\n'


def test_autocrlf_checkout_reports_only_real_edits(repository):
    from daddy_reviews.review_scope import review_scope
    git(repository, 'config', 'core.autocrlf', 'true')
    (repository / 'keep.py').write_bytes(b'def keep():\r\n    return 99\r\n')
    with review_scope(repository, 'working') as (_, patch, _):
        assert '-    return 1' in patch and '+    return 99' in patch
        assert '-def keep' not in patch and '\r' not in patch


def test_clean_submodule_is_not_a_change(repository):
    from daddy_reviews.review_scope import review_scope
    nested = repository / 'vendor'
    nested.mkdir()
    git(nested, 'init', '-q')
    (nested / 'lib.py').write_text('lib = 1\n')
    commit_all(nested)
    git(repository, 'add', 'vendor')
    git(repository, 'commit', '-qm', 'test: gitlink')
    with review_scope(repository, 'working') as (_, patch, provenance):
        assert patch == '' and provenance['excluded_changes'] == []


def test_root_commit_mode_reviews_the_whole_first_commit(tmp_path):
    from daddy_reviews.review_scope import review_scope
    git(tmp_path, 'init', '-q')
    (tmp_path / 'app.py').write_text(BUG)
    commit_all(tmp_path)
    with review_scope(tmp_path, 'commit') as (source, patch, provenance):
        assert changed(patch) == {('', 'app.py', 'added')}
        assert provenance['base_commit'] is None
        assert (source / 'app.py').read_text() == BUG


def test_many_modified_files_are_diffed_in_one_git_process(repository, monkeypatch):
    from daddy_reviews import git_review_scope as objects
    from daddy_reviews.review_scope import review_scope
    for index in range(60):
        (repository / f'm{index}.py').write_text(f'value = {index}\n')
    commit_all(repository)
    for index in range(60):
        (repository / f'm{index}.py').write_text(f'value = {index + 1}\n')
    calls = []
    original = objects._git

    def counting(root, args, *rest, **kwargs):
        calls.append(args[0] if not args[0].startswith('--') else args[1])
        return original(root, args, *rest, **kwargs)
    monkeypatch.setattr(objects, '_git', counting)
    with review_scope(repository, 'working') as (_, patch, _):
        assert len(changed(patch)) == 60
        assert calls.count('diff') + calls.count('diff-tree') <= 2


# --- Snapshot lifecycle safety -------------------------------------------------

def test_release_refuses_forged_scope_records(tmp_path):
    from daddy_reviews.review_scope import SCOPE_DIR_FORMAT, release_scope
    for name, extra in (('precious', None), ('daddy-scope-forged', 'data.txt')):
        victim = tmp_path / name
        victim.mkdir()
        (victim / 'scope.json').write_text(json.dumps({'format': SCOPE_DIR_FORMAT, 'provenance': {}}))
        if extra:
            (victim / extra).write_text('keep')
        with pytest.raises(DiffError, match='not a Daddy Reviews scope'):
            release_scope(victim)
        assert (victim / 'scope.json').exists()


def test_release_refuses_a_copied_scope(repository, tmp_path):
    import shutil as sh
    from daddy_reviews.review_scope import materialize_scope, release_scope
    scope = materialize_scope(repository, 'repo', parent=tmp_path / 's')
    copy = tmp_path / 's' / 'daddy-scope-copy'
    sh.copytree(scope['scope_dir'], copy)
    with pytest.raises(DiffError, match='not a Daddy Reviews scope'):
        release_scope(copy)
    release_scope(Path(scope['scope_dir']))


def test_interrupted_release_keeps_the_scope_marker(repository, tmp_path, monkeypatch):
    from daddy_reviews import review_scope as scopes
    scope = scopes.materialize_scope(repository, 'repo', parent=tmp_path / 's')
    directory = Path(scope['scope_dir'])

    def fail(path, *args, **kwargs):
        marker = Path(path) / 'scope.json'
        if marker.exists():  # a whole-directory rmtree may delete the marker first
            marker.unlink()
        raise OSError('interrupted')
    monkeypatch.setattr(scopes.shutil, 'rmtree', fail)
    with pytest.raises(OSError):
        scopes.release_scope(directory)
    assert (directory / 'scope.json').exists()
    monkeypatch.undo()
    scopes.release_scope(directory)
    assert not directory.exists()


def test_parent_with_dotdot_cannot_reach_the_worktree(repository):
    from daddy_reviews.review_scope import materialize_scope
    sneaky = repository / '.git' / 'missing' / '..' / '..' / 'scopes'
    with pytest.raises(DiffError, match=r'"\.\." components'):
        materialize_scope(repository, 'working', parent=sneaky)
    assert not (repository / 'scopes').exists()


def test_case_variant_parent_cannot_reach_the_worktree(repository):
    from daddy_reviews.review_scope import materialize_scope
    variant = repository.parent / repository.name.upper() / 'snap'
    if not variant.parent.exists():
        pytest.skip('case-sensitive file system')
    with pytest.raises(DiffError, match='outside the working tree'):
        materialize_scope(repository, 'working', parent=variant)
    assert not (repository / 'snap').exists()


@pytest.mark.parametrize('mode', ['working', 'branch'])
def test_temp_directory_inside_worktree_is_never_used(repository, monkeypatch, mode):
    import tempfile
    from daddy_reviews.review_scope import materialize_scope, release_scope, review_scope
    base = git(repository, 'rev-parse', 'HEAD')
    (repository / 'new.py').write_text(UNTRACKED_BUG)
    commit_all(repository)
    inside = repository / 'tmp'
    inside.mkdir()
    monkeypatch.setattr(tempfile, 'tempdir', str(inside))
    args = {'base': base} if mode == 'branch' else {}
    with review_scope(repository, mode, **args) as (source, _, provenance):
        assert list(inside.iterdir()) == []
        assert not any('daddy-' in row['path'] for row in provenance['files'])
        assert Path(os.path.realpath(source)).is_relative_to(os.path.realpath(repository / '.git'))
    scope = materialize_scope(repository, mode, **args)
    assert list(inside.iterdir()) == []
    assert Path(os.path.realpath(scope['scope_dir'])).is_relative_to(os.path.realpath(repository / '.git'))
    release_scope(Path(scope['scope_dir']))


def scope_dirs(root):
    parent = root / '.git' / 'daddy-reviews' / 'scopes'
    return list(parent.iterdir()) if parent.exists() else []


def test_bridge_materialize_with_no_changes_leaves_no_snapshot(repository):
    code, result = bridge('--root', str(repository), '--scope', 'working', '--materialize')
    assert code == 2 and result['status'] == 'no_changes'
    assert 'snapshot' not in result
    assert scope_dirs(repository) == []


def test_bridge_materialize_releases_on_analysis_failure(repository, tmp_path):
    (repository / 'new.py').write_text(UNTRACKED_BUG)
    script = tmp_path / 'fail.py'
    script.write_text(
        'import runpy, sys\n'
        f'sys.path.insert(0, {str(PLUGIN / "src")!r})\n'
        'import daddy_reviews.review as review\n'
        'def boom(*a, **k):\n    raise RuntimeError("analysis failed")\n'
        'review.review_patch = boom\n'
        f'sys.argv = ["claude_review.py", "--root", {str(repository)!r}, "--scope", "working", "--materialize"]\n'
        f'runpy.run_path({str(PLUGIN / "scripts" / "claude_review.py")!r}, run_name="__main__")\n')
    process = subprocess.run([sys.executable, '-I', str(script)], capture_output=True, text=True, timeout=60,
                             env={k: v for k, v in os.environ.items() if not k.startswith('GIT_')})
    assert process.returncode == 2
    assert json.loads(process.stdout)['status'] == 'abstained'
    assert scope_dirs(repository) == []


@pytest.mark.parametrize('alias', ['architecture', 'decision'])
def test_bridge_whole_repository_aliases(repository, alias):
    code, result = bridge('--root', str(repository), '--scope', alias)
    assert result['selection']['scope'] == 'repo'
    assert result['status'] == 'evidence_generated' and code == 0


def test_bridge_argument_errors_are_json_abstentions(repository):
    code, result = bridge('--root', str(repository), '--scope', 'bogus')
    assert code == 2 and result['status'] == 'abstained'


# --- Second adversarial round (wf_688ae16c-e58) -------------------------------

def test_load_scope_preserves_lone_carriage_returns(repository, tmp_path):
    from daddy_reviews.review_scope import load_scope, materialize_scope, release_scope
    (repository / 'cr.py').write_bytes(b'a = 1\rb = 2\nc = 3\n')
    scope = materialize_scope(repository, 'working', parent=tmp_path / 's')
    _, patch, _ = load_scope(Path(scope['scope_dir']))
    assert patch == scope['patch'] and '\r' in patch
    release_scope(Path(scope['scope_dir']))


def test_bridge_reports_changes_that_are_all_excluded(repository):
    base = git(repository, 'rev-parse', 'HEAD')
    (repository / 'logo.bin').write_bytes(b'\0\1\2' * 100)
    commit_all(repository)
    code, result = bridge('--root', str(repository), '--scope', 'branch', '--base', base, '--materialize')
    assert code == 0 and result['status'] == 'evidence_generated'
    assert result['review']['provenance']['excluded_changes'][0]['reason'] == 'binary_or_non_utf8'
    assert Path(result['snapshot']['scope_dir']).exists()
    cli = [sys.executable, '-I', str(PLUGIN / 'scripts' / 'daddy_cli.py')]
    subprocess.run([*cli, 'scope-release', '--scope-dir', result['snapshot']['scope_dir']], check=True,
                   capture_output=True, timeout=60)


def test_staged_scope_ignores_intent_to_add_entries(repository):
    from daddy_reviews.review_scope import review_scope
    (repository / 'later.py').write_text('later = 1\n')
    git(repository, 'add', '-N', 'later.py')
    (repository / 'empty.py').write_text('')
    git(repository, 'add', 'empty.py')
    with review_scope(repository, 'staged') as (_, _, provenance):
        changed_paths = {row['path'] for row in provenance['files']}
        assert 'later.py' not in changed_paths and 'empty.py' in changed_paths
    with review_scope(repository, 'working') as (_, patch, _):
        assert ('', 'later.py', 'added') in changed(patch)


def test_attribute_driven_crlf_checkout_shows_only_real_edits(repository):
    from daddy_reviews.review_scope import review_scope
    (repository / 'many.py').write_text(''.join(f'line_{i} = {i}\n' for i in range(20)))
    commit_all(repository)
    text = ''.join(f'line_{i} = {i if i != 7 else 70}\n' for i in range(20))
    (repository / 'many.py').write_bytes(text.replace('\n', '\r\n').encode())
    (repository / 'keep.py').write_bytes(b'def keep():\r\n    return 1\r\n')
    with review_scope(repository, 'working') as (_, patch, provenance):
        removed = [line for line in patch.splitlines() if line.startswith('-') and not line.startswith('---')]
        assert removed == ['-line_7 = 7'] and '+line_7 = 70' in patch and '\r' not in patch
        assert changed(patch) == {('many.py', 'many.py', 'modified')}
        assert provenance['eol_normalized_files'] == ['keep.py']  # many.py is a reviewed content edit


def test_symlinks_checked_out_as_files_are_not_changes(repository):
    from daddy_reviews.review_scope import review_scope
    (repository / 'link').symlink_to('keep.py')
    commit_all(repository)
    git(repository, 'config', 'core.symlinks', 'false')
    (repository / 'link').unlink()
    (repository / 'link').write_text('keep.py')
    with review_scope(repository, 'working') as (_, patch, provenance):
        assert patch == '' and provenance['excluded_changes'] == []


def test_unchanged_excluded_files_with_crlf_checkout_are_not_changes(repository):
    from daddy_reviews.review_scope import review_scope
    (repository / '.env').write_text('A=1\nB=2\n')
    commit_all(repository)
    (repository / '.env').write_bytes(b'A=1\r\nB=2\r\n')
    with review_scope(repository, 'working') as (_, _, provenance):
        assert provenance['excluded_changes'] == []


def test_untracked_unsafe_names_are_disclosed_not_fatal(repository):
    from daddy_reviews.review_scope import review_scope
    (repository / 'Icon\r').write_text('')
    (repository / 'new.py').write_text(UNTRACKED_BUG)
    with review_scope(repository, 'working') as (_, patch, provenance):
        assert ('', 'new.py', 'added') in changed(patch)
        assert {'path': '"Icon\\r"', 'reason': 'unsafe_path'} in provenance['excluded_files']


def test_working_and_staged_reject_an_explicit_head(repository):
    from daddy_reviews.review_scope import review_scope
    for mode in ('working', 'staged'):
        with pytest.raises(DiffError, match='always compares against HEAD'):
            with review_scope(repository, mode, head='HEAD~0'):
                pytest.fail('head was ignored')


def test_specific_errors_for_non_repositories_and_shallow_parents(repository, tmp_path):
    from daddy_reviews.review_scope import review_scope
    plain = tmp_path / 'plain'
    plain.mkdir()
    with pytest.raises(DiffError, match='not inside a Git repository'):
        with review_scope(plain, 'working'):
            pass
    (repository / 'second.py').write_text('second = 1\n')
    commit_all(repository)
    shallow = tmp_path / 'shallow'
    subprocess.run(['git', 'clone', '-q', '--depth', '1', f'file://{repository}', str(shallow)],
                   check=True, capture_output=True, timeout=60,
                   env={k: v for k, v in os.environ.items() if not k.startswith('GIT_')})
    with pytest.raises(DiffError, match='shallow clone'):
        with review_scope(shallow, 'commit'):
            pass


def test_edits_to_existing_files_outrank_new_files_under_patch_limit(repository, monkeypatch):
    from daddy_reviews import git_review_scope as objects
    from daddy_reviews.review_scope import review_scope
    for index in range(40):
        (repository / f'gen_{index:02d}.js').write_text(f'var g{index} = 1;\n')
    # The edit is larger than any single addition, so only its rank can put it first.
    (repository / 'keep.py').write_text('def keep():\n' + ''.join(f'    v{i} = {i}\n' for i in range(40)))
    monkeypatch.setattr(objects, 'MAX_PATCH_BYTES', 2000)
    with review_scope(repository, 'working') as (_, patch, provenance):
        assert ('keep.py', 'keep.py', 'modified') in changed(patch)
        assert any(row['reason'] == 'patch_size_limit' for row in provenance['excluded_changes'])


def test_binary_changes_never_consume_the_changed_text_budget(repository, monkeypatch):
    from daddy_reviews import git_review_scope as objects
    from daddy_reviews.review_scope import review_scope
    base = git(repository, 'rev-parse', 'HEAD')
    for index in range(5):
        (repository / f'asset_{index}.bin').write_bytes(bytes([0, index]) * 3000)
    (repository / 'keep.py').write_text('def keep():\n    return 99\n')
    commit_all(repository)
    monkeypatch.setattr(objects, 'MAX_SOURCE_BYTES', 5000)
    with review_scope(repository, 'branch', base=base) as (_, patch, provenance):
        assert ('keep.py', 'keep.py', 'modified') in changed(patch)
        reasons = {row['new_path']: row['reason'] for row in provenance['excluded_changes']}
        assert set(reasons.values()) == {'binary_or_non_utf8'}


def test_patch_never_cites_files_missing_from_the_snapshot(repository, monkeypatch):
    from daddy_reviews import git_review_scope as objects
    from daddy_reviews.review_scope import review_scope
    base = git(repository, 'rev-parse', 'HEAD')
    for index in range(30):
        (repository / f'mod_{index:02d}.py').write_text(f'value_{index} = {"1" * 300}\n')
    commit_all(repository)
    monkeypatch.setattr(objects, 'MAX_SOURCE_BYTES', 4000)
    with review_scope(repository, 'branch', base=base) as (source, patch, provenance):
        for item in parse_diff(patch):
            assert (source / item.new_path).is_file(), item.new_path
        assert any(row['reason'] == 'source_size_limit' for row in provenance['excluded_changes'])


def test_exhausted_patch_budget_stops_diffing(repository, monkeypatch):
    from daddy_reviews import git_review_scope as objects
    from daddy_reviews.review_scope import review_scope
    for index in range(200):
        (repository / f'm{index:03d}.py').write_text(f'value = {index}\n')
    base = commit_all(repository)
    for index in range(200):
        (repository / f'm{index:03d}.py').write_text(f'value = {index + 1}\n')
    commit_all(repository)
    monkeypatch.setattr(objects, 'MAX_PATCH_BYTES', 300)
    monkeypatch.setattr(objects, 'DIFF_BATCH', 10)
    calls = []
    original = objects._diff_trees
    monkeypatch.setattr(objects, '_diff_trees', lambda *a, **k: calls.append(1) or original(*a, **k))
    with review_scope(repository, 'branch', base=base) as (_, _, provenance):
        assert sum(row['reason'] == 'patch_size_limit' for row in provenance['excluded_changes']) > 190
    assert len(calls) <= 10  # bisection of the first window only, not one per pair


def test_review_id_changes_when_an_excluded_file_changes(repository):
    from daddy_reviews.review_scope import review_scope
    (repository / 'logo.bin').write_bytes(b'\0' * 10)
    commit_all(repository)
    ids = []
    for content in (b'\0' * 11, b'\0' * 12):
        (repository / 'logo.bin').write_bytes(content)
        with review_scope(repository, 'working') as (_, _, provenance):
            ids.append(provenance['review_id'])
    assert ids[0] != ids[1]


def test_release_removes_unreadable_directories(repository, tmp_path):
    from daddy_reviews.review_scope import materialize_scope, release_scope
    (repository / 'pkg' / 'sub').mkdir(parents=True)
    (repository / 'pkg' / 'sub' / 'deep.py').write_text('deep = 1\n')
    scope = materialize_scope(repository, 'working', parent=tmp_path / 's')
    source = Path(scope['source_root'])
    (source / 'pkg').chmod(0o755)
    (source / 'pkg' / 'sub').chmod(0o000)
    (source / 'pkg').chmod(0o555)
    release_scope(Path(scope['scope_dir']))
    assert not Path(scope['scope_dir']).exists()


def test_bridge_releases_snapshot_when_terminated(repository, tmp_path):
    import signal
    import time
    (repository / 'new.py').write_text(UNTRACKED_BUG)
    script = tmp_path / 'slow.py'
    script.write_text(
        'import runpy, sys, time\n'
        f'sys.path.insert(0, {str(PLUGIN / "src")!r})\n'
        'import daddy_reviews.review as review\n'
        'def slow(*a, **k):\n    print("READY", file=sys.stderr, flush=True)\n    time.sleep(60)\n'
        'review.review_patch = slow\n'
        f'sys.argv = ["claude_review.py", "--root", {str(repository)!r}, "--scope", "working", "--materialize"]\n'
        f'runpy.run_path({str(PLUGIN / "scripts" / "claude_review.py")!r}, run_name="__main__")\n')
    process = subprocess.Popen([sys.executable, '-I', str(script)], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               text=True, env={k: v for k, v in os.environ.items() if not k.startswith('GIT_')})
    assert process.stderr.readline().strip() == 'READY'
    assert len(scope_dirs(repository)) == 1
    process.send_signal(signal.SIGTERM)
    out, _ = process.communicate(timeout=30)
    assert process.returncode == 2 and json.loads(out)['status'] == 'abstained'
    assert scope_dirs(repository) == []


def test_scope_sweep_releases_only_old_orphans(repository, capsys):
    from daddy_reviews.review_scope import materialize_scope
    old = Path(materialize_scope(repository, 'repo', location='git-dir')['scope_dir'])
    fresh = Path(materialize_scope(repository, 'repo', location='git-dir')['scope_dir'])
    stray = old.parent / 'not-a-scope'
    stray.mkdir()
    os.utime(old, (1, 1))
    main(['scope-sweep', '--root', str(repository), '--older-than-minutes', '60'])
    result = json.loads(capsys.readouterr().out)
    assert result['released'] == [str(old)] and not old.exists()
    assert fresh.exists() and stray.exists()
    main(['scope-sweep', '--root', str(repository), '--older-than-minutes', '0'])
    assert not fresh.exists() and stray.exists()


@pytest.mark.parametrize('name', ['keys/deploy.ppk', 'id_xmss', '.ssh/identity', '.vault-token', '.s3cfg',
                                  '.boto', '_netrc', '.dockercfg', '.terraformrc', 'credentials.tfrc.json',
                                  '.config/gcloud/application_default_credentials.json', 'k8s/secrets.yaml'])
def test_more_credential_stores_are_withheld(repository, name):
    from daddy_reviews.review_scope import review_scope
    path = repository / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('token = "store-secret"\n')
    with review_scope(repository, 'working') as (source, patch, _):
        assert 'store-secret' not in patch and not (source / name).exists()


def test_putty_private_key_content_is_withheld(repository):
    from daddy_reviews.review_scope import review_scope
    (repository / 'notes.txt').write_text('PuTTY-User-Key-File-3: ssh-ed25519\nEncryption: none\nputty-material\n')
    with review_scope(repository, 'working') as (_, patch, _):
        assert 'putty-material' not in patch


def test_duplicate_content_cannot_cite_unmaterialized_source(repository, monkeypatch):
    from daddy_reviews import git_review_scope as objects
    from daddy_reviews.review_scope import review_scope
    base = git(repository, 'rev-parse', 'HEAD')
    body = 'shared = "' + 'x' * 300 + '"\n'
    (repository / 'a_copy.py').write_text(body)
    (repository / 'b_copy.py').write_text(body)
    commit_all(repository)
    monkeypatch.setattr(objects, 'MAX_SOURCE_BYTES', 500)
    with review_scope(repository, 'branch', base=base) as (source, patch, provenance):
        assert changed(patch) == {('', 'a_copy.py', 'added')}
        assert (source / 'a_copy.py').exists() and not (source / 'b_copy.py').exists()
        assert {'old_path': '', 'new_path': 'b_copy.py', 'status': 'added',
                'reason': 'source_size_limit'} in provenance['excluded_changes']


def test_created_snapshot_is_rechecked_after_a_parent_swap(repository, tmp_path, monkeypatch):
    from daddy_reviews import review_scope as scopes
    inside = repository / 'swapped'
    inside.mkdir()
    real = scopes.mkdtemp
    # Simulates the parent being replaced by a link into the worktree after the pre-check.
    monkeypatch.setattr(scopes, 'mkdtemp', lambda prefix, dir: real(prefix=prefix, dir=str(inside)))
    with pytest.raises(DiffError, match='outside the working tree'):
        scopes.materialize_scope(repository, 'working', parent=tmp_path / 'parent')
    assert list(inside.iterdir()) == []


# --- Third adversarial round (wf_5bb7a47c-1d1) ---------------------------------

@pytest.mark.parametrize('kind', ['unsafe_name', 'nested_repository'])
def test_untracked_entries_that_cannot_be_captured_are_still_changes(repository, kind):
    if kind == 'unsafe_name':
        (repository / 'Icon\r').write_text('')
        expected = ('"Icon\\r"', 'unsafe_path')
    else:
        nested = repository / 'vendored'
        nested.mkdir()
        git(nested, 'init', '-q')
        (nested / 'lib.py').write_text('lib = 1\n')
        expected = ('vendored', 'nested_repository')
    code, result = bridge('--root', str(repository), '--scope', 'working', '--materialize')
    assert code == 0 and result['status'] == 'evidence_generated'
    rows = result['review']['provenance']['excluded_changes']
    assert {'old_path': '', 'new_path': expected[0], 'status': 'added', 'reason': expected[1]} in rows
    assert expected[0] in result['selection']['untracked_files']
    cli = [sys.executable, '-I', str(PLUGIN / 'scripts' / 'daddy_cli.py')]
    subprocess.run([*cli, 'scope-release', '--scope-dir', result['snapshot']['scope_dir']], check=True,
                   capture_output=True, timeout=60)


@pytest.mark.parametrize('raw, quoted', [(b'ctl\x01.py', '"ctl\\001.py"'), (b'caf\xe9.py', '"caf\\351.py"')])
def test_unsafe_untracked_names_use_git_octal_quoting(repository, raw, quoted):
    from daddy_reviews.review_scope import review_scope
    try:
        (repository / os.fsdecode(raw)).write_text('x = 1\n')
    except OSError as exc:  # APFS refuses names that are not UTF-8
        pytest.skip(f'file system refuses this name: {exc.strerror}')
    with review_scope(repository, 'working') as (_, _, provenance):
        assert {'path': quoted, 'reason': 'unsafe_path'} in provenance['excluded_files']


def test_crlf_checkout_reads_indexed_blobs_in_one_batch(repository, monkeypatch):
    from daddy_reviews import git_review_scope as objects
    from daddy_reviews.review_scope import review_scope
    for index in range(30):
        (repository / f'c{index:02d}.py').write_text('a = 1\nb = 2\n')
    commit_all(repository)
    for index in range(30):
        (repository / f'c{index:02d}.py').write_bytes(f'a = 1\r\nb = {index + 3}\r\n'.encode())
    reads = []
    original = objects._read_blobs
    monkeypatch.setattr(objects, '_read_blobs', lambda repo, oids, deadline: reads.append(len(oids))
                        or original(repo, oids, deadline))
    with review_scope(repository, 'working') as (_, patch, provenance):
        assert len(changed(patch)) == 30 and '\r' not in patch
        assert provenance['eol_normalized_files'] == []  # content edits are reviewed, not listed
    assert sum(1 for count in reads if count) <= 3


def test_line_ending_only_edit_is_visible_in_identity_and_bridge(repository):
    from daddy_reviews.review_scope import review_scope
    with review_scope(repository, 'working') as (_, _, clean):
        pass
    (repository / 'keep.py').write_bytes(b'def keep():\r\n    return 1\r\n')
    with review_scope(repository, 'working') as (_, patch, edited):
        assert patch == '' and edited['eol_normalized_files'] == ['keep.py']
    assert edited['snapshot_id'] != clean['snapshot_id'] and edited['review_id'] != clean['review_id']
    code, result = bridge('--root', str(repository), '--scope', 'working')
    assert code == 2 and result['selection']['eol_normalized_files'] == ['keep.py']
    assert 'Line-ending-only' in result['notice']


def test_diff_windows_stop_at_the_remaining_patch_budget(repository, monkeypatch):
    from daddy_reviews import git_review_scope as objects
    from daddy_reviews.review_scope import review_scope
    for index in range(40):
        (repository / f'big{index:02d}.py').write_text(''.join(f'v{j} = {j}\n' for j in range(400)))
    base = commit_all(repository)
    for index in range(40):
        (repository / f'big{index:02d}.py').write_text(''.join(f'v{j} = {j + 1}\n' for j in range(400)))
    commit_all(repository)
    monkeypatch.setattr(objects, 'MAX_PATCH_BYTES', 20_000)
    diffed = []
    original = objects._diff_trees
    monkeypatch.setattr(objects, '_diff_trees', lambda repo, pairs, *a: diffed.append(len(pairs))
                        or original(repo, pairs, *a))
    with review_scope(repository, 'branch', base=base) as (_, patch, provenance):
        assert len(patch.encode()) <= 20_000
    assert sum(diffed) < 20  # far fewer than the 40 changed pairs


def test_edit_budget_counts_only_snapshot_bytes(repository, monkeypatch):
    from daddy_reviews import git_review_scope as objects
    from daddy_reviews.review_scope import review_scope
    (repository / 'shrink.py').write_text('x = 1\n' * 500)
    base = commit_all(repository)
    (repository / 'shrink.py').write_text('x = 1\n')
    commit_all(repository)
    monkeypatch.setattr(objects, 'MAX_SOURCE_BYTES', 1000)
    with review_scope(repository, 'branch', base=base) as (source, patch, _):
        assert ('shrink.py', 'shrink.py', 'modified') in changed(patch)
        assert (source / 'shrink.py').exists()


def test_staged_additions_outrank_untracked_and_small_edits_outrank_large(repository, monkeypatch):
    from daddy_reviews import git_review_scope as objects
    from daddy_reviews.review_scope import review_scope
    (repository / 'data.csv').write_text('row\n' * 400)
    commit_all(repository)
    for index in range(30):
        (repository / f'gen_{index:02d}.js').write_text('var x = 1;\n' * 20)
    (repository / 'aaa_feature.py').write_text('feature = 1\n')
    git(repository, 'add', 'aaa_feature.py')
    (repository / 'data.csv').write_text('changed\n' * 400)
    (repository / 'keep.py').write_text('def keep():\n    return 99\n')
    monkeypatch.setattr(objects, 'MAX_PATCH_BYTES', 900)
    with review_scope(repository, 'working') as (_, patch, _):
        paths = changed(patch)
        assert ('keep.py', 'keep.py', 'modified') in paths
        assert ('', 'aaa_feature.py', 'added') in paths
        assert ('data.csv', 'data.csv', 'modified') not in paths  # large edit yields to small ones


def test_signal_handler_ignores_later_signals_during_cleanup():
    import importlib.util
    import signal
    spec = importlib.util.spec_from_file_location('bridge_module', PLUGIN / 'scripts' / 'claude_review.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    previous = signal.getsignal(signal.SIGTERM)
    try:
        with pytest.raises(module.ReviewAbstention):
            module._terminate(signal.SIGTERM, None)
        assert signal.getsignal(signal.SIGTERM) == signal.SIG_IGN
    finally:
        signal.signal(signal.SIGTERM, previous)
        if hasattr(signal, 'SIGHUP'):
            signal.signal(signal.SIGHUP, signal.SIG_DFL)


def test_bridge_releases_snapshot_if_output_is_interrupted(repository, tmp_path):
    (repository / 'new.py').write_text(UNTRACKED_BUG)
    script = tmp_path / 'interrupted.py'
    script.write_text(
        'import runpy, sys\n'
        f'sys.path.insert(0, {str(PLUGIN / "src")!r})\n'
        'real = sys.stdout.write\n'
        'state = {"calls": 0}\n'
        'def write(text):\n'
        '    state["calls"] += 1\n'
        '    if state["calls"] == 1:\n'
        '        raise RuntimeError("terminated while printing")\n'
        '    return real(text)\n'
        'sys.stdout.write = write\n'
        f'sys.argv = ["claude_review.py", "--root", {str(repository)!r}, "--scope", "working", "--materialize"]\n'
        f'runpy.run_path({str(PLUGIN / "scripts" / "claude_review.py")!r}, run_name="__main__")\n')
    process = subprocess.run([sys.executable, '-I', str(script)], capture_output=True, text=True, timeout=60,
                             env={k: v for k, v in os.environ.items() if not k.startswith('GIT_')})
    assert process.returncode == 2 and json.loads(process.stdout)['status'] == 'abstained'
    assert scope_dirs(repository) == []


def test_killed_capture_leaves_a_sweepable_marker(repository, tmp_path):
    script = tmp_path / 'killed.py'
    script.write_text(
        'import os, signal, sys\n'
        f'sys.path.insert(0, {str(PLUGIN / "src")!r})\n'
        'from daddy_reviews import review_scope as scopes\n'
        'def die(source, target, **k):\n'
        '    os.makedirs(target)\n    open(os.path.join(target, "partial.py"), "w").close()\n'
        '    os.kill(os.getpid(), signal.SIGKILL)\n'
        'scopes.shutil.copytree = die  # killed part-way through writing the snapshot\n'
        f'scopes.materialize_scope({str(repository)!r}, "working", location="git-dir")\n')
    process = subprocess.run([sys.executable, '-I', str(script)], capture_output=True, timeout=60)
    assert process.returncode != 0
    assert len(scope_dirs(repository)) == 1
    assert (scope_dirs(repository)[0] / 'source' / 'partial.py').exists()
    main(['scope-sweep', '--root', str(repository), '--older-than-minutes', '0'])
    assert scope_dirs(repository) == []


def test_incomplete_capture_never_verifies(repository, tmp_path):
    from daddy_reviews.review_scope import SCOPE_DIR_FORMAT, verify_scope
    directory = tmp_path / 'daddy-scope-partial'
    directory.mkdir()
    (directory / 'scope.json').write_text(json.dumps({'format': SCOPE_DIR_FORMAT, 'state': 'incomplete',
                                                      'scope_dir': str(directory), 'provenance': {}}))
    with pytest.raises(DiffError, match='did not complete'):
        verify_scope(directory)


def test_release_accepts_another_spelling_of_the_same_directory(repository, tmp_path):
    from daddy_reviews.review_scope import materialize_scope, release_scope
    scope = materialize_scope(repository, 'repo', parent=tmp_path / 'Scopes')
    variant = Path(str(scope['scope_dir']).replace('/Scopes/', '/SCOPES/'))
    if not variant.exists():
        release_scope(Path(scope['scope_dir']))
        pytest.skip('case-sensitive file system')
    release_scope(variant)
    assert not Path(scope['scope_dir']).exists()


def test_materialize_explains_non_repositories_and_supports_bare_repositories(repository, tmp_path):
    from daddy_reviews.review_scope import materialize_scope, release_scope
    plain = tmp_path / 'plain'
    plain.mkdir()
    with pytest.raises(DiffError, match='not inside a Git repository'):
        materialize_scope(plain, 'working')
    bare = tmp_path / 'bare.git'
    subprocess.run(['git', 'clone', '-q', '--bare', str(repository), str(bare)], check=True,
                   capture_output=True, timeout=60, env={k: v for k, v in os.environ.items() if not k.startswith('GIT_')})
    with pytest.raises(DiffError, match='bare'):
        materialize_scope(bare, 'working')
    scope = materialize_scope(bare, 'repo', location='git-dir')
    assert (Path(scope['source_root']) / 'keep.py').exists()
    release_scope(Path(scope['scope_dir']))


def test_oversized_unhashable_files_are_listed_once(repository, monkeypatch):
    from daddy_reviews import git_review_scope as objects
    from daddy_reviews import review_scope as scopes
    (repository / 'huge.txt').write_text('x' * 5000)
    commit_all(repository)
    (repository / 'huge.txt').write_text('y' * 5000)
    monkeypatch.setattr(objects, 'MAX_FILE_BYTES', 100)
    monkeypatch.setattr(scopes, 'MAX_HASH_BYTES', 100)
    with scopes.review_scope(repository, 'working') as (_, _, provenance):
        rows = [row for row in provenance['excluded_files'] if row['path'] == 'huge.txt']
        assert rows == [{'path': 'huge.txt', 'reason': 'file_size_limit'}]


def test_quote_raw_bytes_uses_git_octal_escapes():
    from daddy_reviews.git_review_scope import _quote
    assert _quote(b'caf\xe9.py') == '"caf\\351.py"'
    assert _quote(b'Icon\r') == '"Icon\\r"' and _quote('plain.py') == 'plain.py'


def test_small_edits_are_admitted_before_a_large_one_in_the_same_class(repository, monkeypatch):
    from daddy_reviews import git_review_scope as objects
    from daddy_reviews.review_scope import review_scope
    (repository / 'a_big.py').write_text(''.join(f'v{i} = {i}\n' for i in range(60)))
    (repository / 'z_small.py').write_text('s = 1\n')
    commit_all(repository)
    (repository / 'a_big.py').write_text(''.join(f'v{i} = {i + 1}\n' for i in range(60)))
    (repository / 'z_small.py').write_text('s = 2\n')
    with review_scope(repository, 'working') as (_, patch, _):
        sections = {block.split(' ', 1)[0]: len(('diff --git ' + block).encode())
                    for block in patch.split('diff --git ')[1:]}
    # Room for the big edit alone, or the small one alone, but not both.
    monkeypatch.setattr(objects, 'MAX_PATCH_BYTES', sections['a/a_big.py'] + sections['a/z_small.py'] - 1)
    with review_scope(repository, 'working') as (_, patch, provenance):
        assert changed(patch) == {('z_small.py', 'z_small.py', 'modified')}
        assert {'old_path': 'a_big.py', 'new_path': 'a_big.py', 'status': 'modified',
                'reason': 'patch_size_limit'} in provenance['excluded_changes']


# --- Fourth adversarial round (wf_acb8726a-b05) --------------------------------

@pytest.mark.parametrize('mode', ['working', 'staged'])
def test_source_budget_serves_changes_before_unchanged_context(repository, monkeypatch, mode):
    from daddy_reviews import git_review_scope as objects
    from daddy_reviews.review_scope import review_scope
    (repository / 'a_unchanged.txt').write_text('context line\n' * 1000)  # 13,000 bytes: fits alone
    (repository / 'z_changed.txt').write_text('value = 1\n' * 1500)  # 15,000 bytes: fits alone
    commit_all(repository)
    (repository / 'z_changed.txt').write_text('value = 2\n' * 1500)
    if mode == 'staged':
        git(repository, 'add', 'z_changed.txt')
    monkeypatch.setattr(objects, 'MAX_SOURCE_BYTES', 20_000)
    with review_scope(repository, mode) as (source, patch, provenance):
        assert ('z_changed.txt', 'z_changed.txt', 'modified') in changed(patch)
        assert (source / 'z_changed.txt').exists() and not (source / 'a_unchanged.txt').exists()
        assert {'path': 'a_unchanged.txt', 'reason': 'source_size_limit'} in provenance['excluded_files']


def test_committed_source_budget_prefers_small_edits(repository, monkeypatch):
    from daddy_reviews import git_review_scope as objects
    from daddy_reviews.review_scope import review_scope
    (repository / 'a_big.txt').write_text('big = 0\n' * 1000)  # 8,000 bytes: fits alone
    for name in ('z1.txt', 'z2.txt', 'z3.txt'):
        (repository / name).write_text('small = 0\n' * 300)
    base = commit_all(repository)
    (repository / 'a_big.txt').write_text('big = 1\n' * 1000)
    for name in ('z1.txt', 'z2.txt', 'z3.txt'):
        (repository / name).write_text('small = 1\n' * 300)
    commit_all(repository)
    monkeypatch.setattr(objects, 'MAX_SOURCE_BYTES', 15_000)
    with review_scope(repository, 'branch', base=base) as (_, patch, provenance):
        assert {new for _, new, _ in changed(patch)} == {'z1.txt', 'z2.txt', 'z3.txt'}
        assert {'old_path': 'a_big.txt', 'new_path': 'a_big.txt', 'status': 'modified',
                'reason': 'source_size_limit'} in provenance['excluded_changes']


def test_unreadable_tracked_file_is_not_reported_as_untracked(repository):
    from daddy_reviews.review_scope import review_scope
    (repository / 'locked').mkdir()
    (repository / 'locked' / 'a.py').write_text('a = 1\n')
    commit_all(repository)
    (repository / 'locked').chmod(0o000)
    try:
        with review_scope(repository, 'working') as (_, _, provenance):
            assert 'locked/a.py' not in provenance['untracked_files']
            rows = [row for row in provenance['excluded_changes'] if 'locked/a.py' in (row['old_path'], row['new_path'])]
            assert len(rows) == 1 and rows[0]['status'] != 'added'
    finally:
        (repository / 'locked').chmod(0o755)


def test_clean_autocrlf_checkout_lists_no_line_ending_differences(repository):
    from daddy_reviews.review_scope import review_scope
    git(repository, 'config', 'core.autocrlf', 'true')
    for name in ('keep.py', 'gone.py'):
        (repository / name).unlink()
    git(repository, 'checkout', '--', 'keep.py', 'gone.py')
    assert (repository / 'keep.py').read_bytes().count(b'\r\n') == 2
    assert git(repository, 'status', '--porcelain') == ''
    with review_scope(repository, 'working') as (_, patch, provenance):
        assert patch == '' and provenance['eol_normalized_files'] == []
    code, result = bridge('--root', str(repository), '--scope', 'working')
    assert result['status'] == 'no_changes' and 'Line-ending' not in result['notice']


def test_unchanged_crlf_committed_files_need_no_index_reads(repository, monkeypatch):
    from daddy_reviews import review_scope as scopes
    from daddy_reviews.review_scope import review_scope
    for index in range(10):
        (repository / f'w{index}.txt').write_bytes(b'one\r\ntwo\r\n')
    commit_all(repository)
    lookups = []
    original = scopes._read_bounded
    monkeypatch.setattr(scopes, '_read_bounded', lambda repo, oids, deadline: lookups.extend(oids)
                        or original(repo, oids, deadline))
    with review_scope(repository, 'working') as (_, patch, provenance):
        assert patch == '' and provenance['eol_normalized_files'] == []
    assert lookups == []


def test_oversized_indexed_blob_is_not_read_for_a_line_ending_lookup(repository, monkeypatch):
    from daddy_reviews import git_review_scope as objects
    from daddy_reviews import review_scope as scopes
    from daddy_reviews.review_scope import review_scope
    (repository / 'big.txt').write_bytes(b'line\r\n' * 4000)
    commit_all(repository)
    (repository / 'big.txt').write_bytes(b'edited\r\n' + b'line\r\n' * 4000)
    lookups = []
    original = scopes._read_bounded
    monkeypatch.setattr(scopes, '_read_bounded', lambda repo, oids, deadline: lookups.extend(oids)
                        or original(repo, oids, deadline))
    monkeypatch.setattr(objects, 'MAX_FILE_BYTES', 10_000)
    with review_scope(repository, 'working'):
        pass
    assert lookups == []


def test_materialize_from_inside_the_git_directory_is_refused(repository, tmp_path):
    from daddy_reviews.review_scope import materialize_scope
    with pytest.raises(DiffError, match='not from inside the Git directory'):
        materialize_scope(repository / '.git', 'commit', parent=repository / 'inside')
    assert not (repository / 'inside').exists()


def test_signals_are_deferred_until_cleanup_finishes():
    import signal
    from daddy_reviews.git_review_scope import _signals_deferred
    events = []

    def handler(signum, frame):
        events.append('signal')
        raise KeyboardInterrupt
    previous = signal.signal(signal.SIGTERM, handler)
    try:
        with pytest.raises(KeyboardInterrupt):
            with _signals_deferred():
                os.kill(os.getpid(), signal.SIGTERM)
                events.append('cleanup finished')
        assert events == ['cleanup finished', 'signal']
    finally:
        signal.signal(signal.SIGTERM, previous)


def test_interrupted_marker_write_and_empty_snapshot_dirs_are_sweepable(repository, capsys):
    from daddy_reviews.review_scope import SCOPE_DIR_FORMAT, materialize_scope
    scope = Path(materialize_scope(repository, 'repo', location='git-dir')['scope_dir'])
    assert not (scope / 'scope.json.tmp').exists()
    parent = scope.parent
    half = parent / 'daddy-scope-halfwritten'
    half.mkdir()
    (half / 'scope.json').write_text(json.dumps({'format': SCOPE_DIR_FORMAT, 'state': 'incomplete',
                                                 'scope_dir': str(half), 'provenance': {}}))
    (half / 'scope.json.tmp').write_text('{"trunc')
    empty = parent / 'daddy-scope-empty'
    empty.mkdir()
    scratch = parent.parent / 'tmp' / 'daddy-objects-stale'
    scratch.mkdir(parents=True)
    (scratch / 'leftover').write_text('bytes')
    for path in (scope, half, empty, scratch):
        os.utime(path, (1, 1))
    main(['scope-sweep', '--root', str(repository), '--older-than-minutes', '60'])
    result = json.loads(capsys.readouterr().out)
    assert set(result['released']) == {str(scope), str(half), str(empty)}
    assert result['scratch_released'] == [str(scratch)] and not scratch.exists()


def test_interrupted_record_write_keeps_the_previous_marker(tmp_path, monkeypatch):
    from daddy_reviews import review_scope as scopes
    scopes._write_record(tmp_path, {'state': 'incomplete'})

    def killed(*_):
        raise KeyboardInterrupt
    monkeypatch.setattr(scopes.os, 'replace', killed)
    with pytest.raises(KeyboardInterrupt):
        scopes._write_record(tmp_path, {'state': 'complete'})
    assert json.loads((tmp_path / 'scope.json').read_text()) == {'state': 'incomplete'}


def test_exhausted_diff_time_is_disclosed_not_fatal(repository, monkeypatch):
    from daddy_reviews import git_review_scope as objects
    from daddy_reviews.review_scope import review_scope
    base = git(repository, 'rev-parse', 'HEAD').strip()
    (repository / 'keep.py').write_text('changed = True\n')
    (repository / 'fresh.py').write_text('new = 1\n')
    commit_all(repository)
    monkeypatch.setattr(objects, 'DIFF_SHARE', 0)
    with review_scope(repository, 'branch', base=base) as (_, patch, provenance):
        assert ('', 'fresh.py', 'added') in changed(patch)
        assert {'old_path': 'keep.py', 'new_path': 'keep.py', 'status': 'modified',
                'reason': 'diff_time_limit'} in provenance['excluded_changes']


def test_scope_command_turns_termination_into_cleanup(repository, capsys):
    import signal
    from daddy_reviews.review_scope import release_scope
    previous = {number: signal.getsignal(number) for number in (signal.SIGTERM, signal.SIGHUP)}
    try:
        main(['scope', '--root', str(repository), '--mode', 'repo', '--scope-location', 'git-dir'])
        handlers = {signal.getsignal(number) for number in previous}
        assert all(callable(handler) and handler not in (signal.SIG_DFL, signal.SIG_IGN) for handler in handlers)
        with pytest.raises(SystemExit) as stopped:
            signal.getsignal(signal.SIGTERM)(signal.SIGTERM, None)
        assert stopped.value.code == 128 + signal.SIGTERM
        assert signal.getsignal(signal.SIGHUP) == signal.SIG_IGN  # later signals cannot interrupt cleanup
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)
    release_scope(json.loads(capsys.readouterr().out)['scope_dir'])
