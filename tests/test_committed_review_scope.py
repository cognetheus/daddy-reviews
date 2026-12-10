"""Committed reviews must not consume unrelated working-tree bytes."""
import json
import os
import subprocess

import pytest

from daddy_reviews.cli import main
from daddy_reviews.diff import DiffError
from daddy_reviews.review import review_patch

BUG = "def committed_only():\n    try:\n        raise ValueError()\n    except Exception:\n        pass\n"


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
    git(tmp_path, 'init', '-q')
    git(tmp_path, 'commit', '--allow-empty', '-qm', 'test: base')
    base = git(tmp_path, 'rev-parse', 'HEAD')
    (tmp_path / 'app.py').write_text(BUG)
    git(tmp_path, 'add', '.')
    git(tmp_path, 'commit', '-qm', 'test: regression')
    return tmp_path, base, git(tmp_path, 'rev-parse', 'HEAD')


def cli_review(root, capsys, *args):
    main(['review', '--root', str(root), *args])
    return json.loads(capsys.readouterr().out)


def test_cli_committed_review_ignores_dirty_and_untracked_source(repository, capsys):
    root, base, head = repository
    before = cli_review(root, capsys, '--base', base, '--head', head)
    assert len(before['findings']) == 1
    (root / 'app.py').write_text('def working_tree_only():\n    return 0\n')
    (root / 'caller.py').write_text('committed_only()\n')
    after = cli_review(root, capsys, '--base', base, '--head', head)
    assert after['findings'] == before['findings']
    assert after['changed_python_symbols'] == before['changed_python_symbols']
    assert after['possible_consumers'] == before['possible_consumers']
    assert after['provenance']['head_commit'] == head
    assert after['provenance']['base_commit'] == base
    assert after['provenance']['merge_base_commit'] == base
    assert after['provenance']['source_kind'] == 'git_commit_objects'
    assert after['provenance']['snapshot_id'] == before['provenance']['snapshot_id']


def test_cli_reviews_noncurrent_commit(repository, capsys):
    root, base, head = repository
    (root / 'app.py').write_text('def later():\n    return 0\n')
    git(root, 'add', '.')
    git(root, 'commit', '-qm', 'test: later version')
    result = cli_review(root, capsys, '--base', base, '--head', head)
    assert [s['name'] for s in result['changed_python_symbols']] == ['committed_only']
    assert len(result['findings']) == 1


def test_external_patch_is_explicitly_unauthenticated(repository):
    root, _, _ = repository
    result = review_patch(root, '')
    assert result['provenance']['source_kind'] == 'live_working_tree'
    assert result['provenance']['patch_authenticated'] is False


def test_committed_scope_isolates_git_environment(repository, tmp_path, monkeypatch, capsys):
    root, base, head = repository
    monkeypatch.setenv('GIT_DIR', str(tmp_path / 'nonexistent.git'))
    monkeypatch.setenv('GIT_WORK_TREE', '/nonexistent')
    result = cli_review(root, capsys, '--base', base, '--head', head)
    assert len(result['findings']) == 1


def test_committed_scope_excludes_symlinks_without_reading_target(repository, capsys):
    root, base, _ = repository
    (root / 'linked.py').symlink_to('/etc/passwd')
    git(root, 'add', 'linked.py')
    git(root, 'commit', '-qm', 'test: source symlink')
    result = cli_review(root, capsys, '--base', base)
    assert result['provenance']['coverage'] == 'partial'
    assert {'path': 'linked.py', 'reason': 'symlink'} in result['provenance']['excluded_files']
    assert {'old_path': '', 'new_path': 'linked.py', 'status': 'added',
            'reason': 'symlink'} in result['provenance']['excluded_changes']
    assert 'passwd' not in json.dumps(result['files'])


def test_committed_scope_reads_raw_blobs_without_filters(repository, capsys):
    root, base, _ = repository
    marker = root / 'filter-executed'
    (root / '.gitattributes').write_text('*.py filter=poison diff=poison\n')
    git(root, 'add', '.gitattributes')
    git(root, 'commit', '-qm', 'test: attributes')
    git(root, 'config', 'filter.poison.smudge', f'touch {marker}')
    git(root, 'config', 'diff.poison.textconv', f'touch {marker}')
    git(root, 'config', 'diff.poison.command', f'touch {marker}')
    git(root, 'config', 'diff.external', f'touch {marker}')
    result = cli_review(root, capsys, '--base', base)
    assert len(result['findings']) == 1
    assert not marker.exists()


def test_committed_scope_records_binary_large_files_and_gitlinks(repository, monkeypatch):
    from daddy_reviews import git_review_scope as scopes
    root, base, head = repository
    (root / 'binary.bin').write_bytes(b'\x00binary')
    (root / 'large.txt').write_text('x' * 250)
    git(root, 'add', '.')
    git(root, 'update-index', '--add', '--cacheinfo', f'160000,{head},vendor')
    git(root, 'commit', '-qm', 'test: excluded objects')
    monkeypatch.setattr(scopes, 'MAX_FILE_BYTES', 200)
    with scopes.committed_scope(root, base) as (source, _, provenance):
        assert (source / 'app.py').read_text() == BUG
        assert not (source / 'vendor').exists()
        assert provenance['coverage'] == 'partial'
        assert {row['path']: row['reason'] for row in provenance['excluded_files']} == {
            'binary.bin': 'binary_or_non_utf8', 'large.txt': 'file_size_limit', 'vendor': 'gitlink'}
    assert not source.exists()


def test_committed_scope_deletion_and_rename(repository):
    from daddy_reviews.git_review_scope import committed_scope
    from daddy_reviews.diff import parse_diff
    root, base, head = repository
    git(root, 'mv', 'app.py', 'renamed name.py')
    git(root, 'commit', '-qm', 'test: rename')
    renamed = git(root, 'rev-parse', 'HEAD')
    with committed_scope(root, head, renamed) as (source, patch, _):
        change = parse_diff(patch)[0]
        assert change.status == 'renamed'
        assert (change.old_path, change.new_path) == ('app.py', 'renamed name.py')
        assert (source / change.new_path).read_text() == BUG
    git(root, 'rm', 'renamed name.py')
    git(root, 'commit', '-qm', 'test: delete')
    with committed_scope(root, renamed) as (source, patch, _):
        assert list(source.iterdir()) == []
        assert parse_diff(patch)[0].status == 'deleted'


@pytest.mark.parametrize('ref', ['--help', 'no-such-ref', 'bad\x00ref'])
def test_committed_scope_rejects_invalid_revisions(repository, ref):
    from daddy_reviews.git_review_scope import committed_scope
    with pytest.raises(DiffError):
        with committed_scope(repository[0], ref):
            pytest.fail('Invalid ref reached source review')


@pytest.mark.parametrize('limit', ['MAX_FILES', 'MAX_TREE_BYTES'])
def test_committed_scope_enforces_capture_limits(repository, monkeypatch, limit):
    from daddy_reviews import git_review_scope as scopes
    monkeypatch.setattr(scopes, limit, 0)
    with pytest.raises(DiffError, match='limit'):
        with scopes.committed_scope(repository[0], repository[1]):
            pytest.fail('Exceeded limit reached source review')


def test_aggregate_byte_limits_narrow_coverage_instead_of_aborting(repository, monkeypatch):
    from daddy_reviews import git_review_scope as scopes
    monkeypatch.setattr(scopes, 'MAX_SOURCE_BYTES', 0)
    with scopes.committed_scope(repository[0], repository[1]) as (source, patch, provenance):
        assert provenance['coverage'] == 'partial' and patch == ''
        assert not any(source.rglob('*.py'))
        assert {row['reason'] for row in provenance['excluded_files']} == {'source_size_limit'}
        assert {row['reason'] for row in provenance['excluded_changes']} == {'source_size_limit'}


def test_patch_byte_limit_excludes_changes_instead_of_aborting(repository, monkeypatch):
    from daddy_reviews import git_review_scope as scopes
    monkeypatch.setattr(scopes, 'MAX_PATCH_BYTES', 10)
    with scopes.committed_scope(repository[0], repository[1]) as (source, patch, provenance):
        assert patch == '' and provenance['coverage'] == 'partial'
        assert provenance['files']
        assert {row['reason'] for row in provenance['excluded_changes']} == {'patch_size_limit'}


def test_binary_bytes_do_not_consume_the_text_source_budget(repository, monkeypatch):
    from daddy_reviews import git_review_scope as scopes
    root, base, _ = repository
    (root / 'blob.bin').write_bytes(b'\0' * 5000)
    git(root, 'add', 'blob.bin')
    git(root, 'commit', '-qm', 'test: binary')
    monkeypatch.setattr(scopes, 'MAX_SOURCE_BYTES', 4000)
    with scopes.committed_scope(root, base) as (source, patch, provenance):
        assert {'path': 'blob.bin', 'reason': 'binary_or_non_utf8'} in provenance['excluded_files']
        assert not any(row['reason'] == 'source_size_limit' for row in provenance['excluded_files'])


def test_committed_scope_cleanup_on_consumer_failure(repository):
    from daddy_reviews.git_review_scope import committed_scope
    with pytest.raises(RuntimeError):
        with committed_scope(repository[0], repository[1]) as (source, _, _):
            raise RuntimeError('fixture failure')
    assert not source.exists()


def test_repository_diff_config_cannot_change_patch_markers(repository):
    from daddy_reviews.git_review_scope import committed_scope
    from daddy_reviews.diff import parse_diff
    root, base, _ = repository
    git(root, 'config', 'diff.outputIndicatorNew', '>')
    git(root, 'config', 'diff.outputIndicatorOld', '<')
    git(root, 'config', 'diff.noprefix', 'true')
    git(root, 'config', 'color.ui', 'always')
    git(root, 'config', 'color.diff', 'always')
    with committed_scope(root, base) as (_, patch, _):
        assert parse_diff(patch)[0].added_lines == [1, 2, 3, 4, 5]


@pytest.mark.parametrize('path', ['../escape.py', '/absolute.py', 'C:/device', '.git/config',
                                  'src/../escape.py', 'src\\escape.py', 'src/NUL', 'src/file.py.'])
def test_materialization_rejects_nonportable_or_escaping_paths(path):
    from daddy_reviews.git_review_scope import _safe_path
    assert not _safe_path(path)


def _git_input(root, args, data):
    env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
    return subprocess.run(
        ['git', '-C', str(root), '-c', 'core.hooksPath=/dev/null',
         '-c', 'commit.gpgsign=false', '-c', 'user.name=Scope fixture',
         '-c', 'user.email=fixture@example.invalid', *args], input=data,
        capture_output=True, check=True, text=True, env=env, timeout=15,
    ).stdout.strip()


def test_case_colliding_directories_are_excluded_before_materialization(repository):
    from daddy_reviews.git_review_scope import committed_scope
    root, base, head = repository
    blob = git(root, 'rev-parse', head + ':app.py')
    lower = _git_input(root, ['mktree'], f'100644 blob {blob}\ta.py\n')
    upper = _git_input(root, ['mktree'], f'100644 blob {blob}\tb.py\n')
    tree = _git_input(root, ['mktree'], f'040000 tree {lower}\tsrc\n040000 tree {upper}\tSRC\n')
    commit = _git_input(root, ['commit-tree', tree, '-p', head], 'test: conflicting directories\n')
    with committed_scope(root, base, commit) as (source, _, provenance):
        assert not (source / 'src').exists() and not (source / 'SRC').exists()
        assert provenance['coverage'] == 'partial'
        assert {(row['path'], row['reason']) for row in provenance['excluded_files']} == {
            ('src/a.py', 'path_collision'), ('SRC/b.py', 'path_collision')}


def test_scope_uses_pinned_head_when_branch_moves_mid_capture(repository, monkeypatch):
    from daddy_reviews import git_review_scope as scopes
    root, base, head = repository
    (root / 'app.py').write_text('def later():\n    return 0\n')
    git(root, 'add', '.')
    git(root, 'commit', '-qm', 'test: newer commit')
    later = git(root, 'rev-parse', 'HEAD')
    git(root, 'update-ref', 'refs/heads/review-target', head)
    original = scopes._git

    def move_ref(root_arg, args, limit, deadline, input_data=None):
        if args[0] == 'merge-base':
            git(root, 'update-ref', 'refs/heads/review-target', later)
        return original(root_arg, args, limit, deadline, input_data)

    monkeypatch.setattr(scopes, '_git', move_ref)
    with scopes.committed_scope(root, base, 'review-target') as (source, patch, provenance):
        assert provenance['head_commit'] == head
        assert (source / 'app.py').read_text() == BUG
        assert '+def committed_only():' in patch and 'later' not in patch


def test_scope_preserves_crlf_and_reports_raw_source_hash(repository):
    import hashlib
    from daddy_reviews.git_review_scope import committed_scope
    root, base, _ = repository
    git(root, 'config', 'core.autocrlf', 'false')
    raw = BUG.replace('\n', '\r\n').encode()
    (root / 'app.py').write_bytes(raw)
    git(root, 'add', '.')
    git(root, 'commit', '-qm', 'test: CRLF bytes')
    with committed_scope(root, base) as (source, _, provenance):
        assert (source / 'app.py').read_bytes() == raw
        assert provenance['files'][0]['sha256'] == hashlib.sha256(raw).hexdigest()


def test_scope_timeout_prevents_capture(repository, monkeypatch):
    from daddy_reviews import git_review_scope as scopes
    monkeypatch.setattr(scopes, 'SCOPE_TIMEOUT', 0)
    with pytest.raises(DiffError, match='time budget'):
        with scopes.committed_scope(repository[0], repository[1]):
            pytest.fail('Timed out scope reached review')


def test_corrupted_blob_stream_is_rejected(repository, monkeypatch):
    from daddy_reviews import git_review_scope as scopes
    original = scopes._git

    def corrupt(root, args, limit, deadline, input_data=None):
        raw = original(root, args, limit, deadline, input_data)
        if args[0] == 'cat-file':
            return raw.replace(b'committed_only', b'corrupted_only')
        return raw

    monkeypatch.setattr(scopes, '_git', corrupt)
    with pytest.raises(DiffError, match='object identity'):
        with scopes.committed_scope(repository[0], repository[1]):
            pytest.fail('Corrupt bytes reached review')


@pytest.mark.parametrize('mode', ['stdout', 'stderr', 'timeout'])
def test_git_capture_kills_over_budget_processes(tmp_path, monkeypatch, mode):
    import sys
    from time import monotonic
    from daddy_reviews import git_review_scope as scopes
    original = subprocess.Popen
    processes = []
    script = ('import time; time.sleep(10)' if mode == 'timeout' else
              f'import sys; sys.{mode}.write("x" * 100000); sys.{mode}.flush()')

    def test_process(command, **kwargs):
        process = original([sys.executable, '-c', script], **kwargs)
        processes.append(process)
        return process

    monkeypatch.setattr(scopes.subprocess, 'Popen', test_process)
    with pytest.raises(DiffError, match='timed out|limit'):
        scopes._git(tmp_path, ['fixture'], 64, monotonic() + (0.1 if mode == 'timeout' else 3))
    assert all(process.poll() is not None for process in processes)


def _clean_review(root, base, head):
    from daddy_reviews.review import review_committed
    return review_committed(root, base, head)


@pytest.mark.parametrize('location', ['untracked', 'info', 'global'])
@pytest.mark.parametrize('rule', ['*.py -diff', '*.py binary', '*.py diff=poison'])
def test_uncommitted_attributes_cannot_hide_committed_changes(repository, tmp_path, monkeypatch,
                                                               location, rule):
    root, base, head = repository
    clean = _clean_review(root, base, head)
    assert len(clean['findings']) == 1
    if location == 'untracked':
        (root / '.gitattributes').write_text(rule + '\n')
    elif location == 'info':
        (root / '.git' / 'info').mkdir(exist_ok=True)
        (root / '.git' / 'info' / 'attributes').write_text(rule + '\n')
    else:
        config = tmp_path / 'xdg'
        (config / 'git').mkdir(parents=True)
        (config / 'git' / 'attributes').write_text(rule + '\n')
        monkeypatch.setenv('XDG_CONFIG_HOME', str(config))
        monkeypatch.setenv('HOME', str(tmp_path))
    dirty = _clean_review(root, base, head)
    assert dirty['findings'] == clean['findings']
    assert dirty['provenance']['patch_sha256'] == clean['provenance']['patch_sha256']
    assert dirty['provenance']['review_id'] == clean['provenance']['review_id']
    assert dirty['provenance']['coverage'] == 'complete'


def test_reviewed_commit_attributes_cannot_hide_its_own_changes(tmp_path):
    git(tmp_path, 'init', '-q')
    git(tmp_path, 'commit', '--allow-empty', '-qm', 'test: base')
    base = git(tmp_path, 'rev-parse', 'HEAD')
    (tmp_path / '.gitattributes').write_text('*.py -diff\n*.py binary\n')
    (tmp_path / 'app.py').write_text(BUG)
    git(tmp_path, 'add', '.')
    git(tmp_path, 'commit', '-qm', 'test: self-hiding change')
    result = _clean_review(tmp_path, base, 'HEAD')
    assert len(result['findings']) == 1
    assert result['provenance']['coverage'] == 'complete'


def test_non_utf8_changed_text_is_excluded_without_aborting(repository):
    root, base, head = repository
    (root / 'legacy.py').write_bytes('caf\xe9 = 1\n'.encode('latin-1'))
    git(root, 'add', '.')
    git(root, 'commit', '-qm', 'test: legacy encoding')
    result = _clean_review(root, base, 'HEAD')
    assert len(result['findings']) == 1
    provenance = result['provenance']
    assert provenance['coverage'] == 'partial'
    assert {'path': 'legacy.py', 'reason': 'binary_or_non_utf8'} in provenance['excluded_files']
    assert {'old_path': '', 'new_path': 'legacy.py', 'status': 'added',
            'reason': 'binary_or_non_utf8'} in provenance['excluded_changes']
    assert 'legacy.py' not in {row['new_path'] for row in result['files']}


def test_non_utf8_deleted_text_is_explicitly_excluded(repository):
    root, _, head = repository
    (root / 'legacy.py').write_bytes('caf\xe9 = 1\n'.encode('latin-1'))
    git(root, 'add', '.')
    git(root, 'commit', '-qm', 'test: legacy encoding')
    added = git(root, 'rev-parse', 'HEAD')
    git(root, 'rm', '-q', 'legacy.py')
    git(root, 'commit', '-qm', 'test: delete legacy')
    result = _clean_review(root, added, 'HEAD')
    assert {'old_path': 'legacy.py', 'new_path': '', 'status': 'deleted',
            'reason': 'binary_or_non_utf8'} in result['provenance']['excluded_changes']
    assert result['provenance']['coverage'] == 'partial'


def test_diverged_base_is_reviewed_from_merge_base(repository):
    root, base, head = repository
    git(root, 'checkout', '-q', '-b', 'mainline', base)
    (root / 'mainline.py').write_text('def unrelated():\n    return 1\n')
    git(root, 'add', '.')
    git(root, 'commit', '-qm', 'test: mainline moves on')
    mainline = git(root, 'rev-parse', 'HEAD')
    result = _clean_review(root, mainline, head)
    assert result['provenance']['merge_base_commit'] == base != mainline
    assert [row['new_path'] for row in result['files']] == ['app.py']
    assert len(result['findings']) == 1


def test_criss_cross_history_requires_unambiguous_merge_base(repository):
    from daddy_reviews.git_review_scope import committed_scope
    root, base, _ = repository
    git(root, 'checkout', '-q', '-b', 'left', base)
    (root / 'left.py').write_text('L = 1\n')
    git(root, 'add', '.')
    git(root, 'commit', '-qm', 'test: left')
    left = git(root, 'rev-parse', 'HEAD')
    git(root, 'checkout', '-q', '-b', 'right', base)
    (root / 'right.py').write_text('R = 1\n')
    git(root, 'add', '.')
    git(root, 'commit', '-qm', 'test: right')
    right = git(root, 'rev-parse', 'HEAD')
    git(root, 'merge', '-q', '--no-edit', left)
    right_merge = git(root, 'rev-parse', 'HEAD')
    git(root, 'checkout', '-q', 'left')
    git(root, 'merge', '-q', '--no-edit', right)
    left_merge = git(root, 'rev-parse', 'HEAD')
    with pytest.raises(DiffError, match='unambiguous merge base'):
        with committed_scope(root, left_merge, right_merge):
            pytest.fail('Ambiguous merge base reached review')


def test_replace_objects_cannot_substitute_reviewed_source(repository):
    from daddy_reviews.git_review_scope import committed_scope
    root, base, head = repository
    (root / 'app.py').write_text('def replacement():\n    return 0\n')
    git(root, 'add', '.')
    git(root, 'commit', '-qm', 'test: replacement')
    replacement = git(root, 'rev-parse', 'HEAD')
    git(root, 'replace', head, replacement)
    with committed_scope(root, base, head) as (source, patch, provenance):
        assert (source / 'app.py').read_text() == BUG
        assert 'committed_only' in patch
        assert provenance['head_commit'] == head


def _commit_tree(root, head, entries):
    tree = _git_input(root, ['mktree'], ''.join(f'{mode} {kind} {oid}\t{name}\n'
                                                for mode, kind, oid, name in entries))
    return _git_input(root, ['commit-tree', tree, '-p', head], 'test: crafted tree\n')


def test_nonportable_paths_are_excluded_not_fatal(repository):
    from daddy_reviews.git_review_scope import committed_scope
    root, base, head = repository
    blob = git(root, 'rev-parse', head + ':app.py')
    commit = _commit_tree(root, head, [('100644', 'blob', blob, 'app.py'),
                                       ('100644', 'blob', blob, 'aux.py'),
                                       ('100644', 'blob', blob, 'trailing.')])
    with committed_scope(root, base, commit) as (source, patch, provenance):
        assert (source / 'app.py').read_text() == BUG
        assert not (source / 'aux.py').exists()
        assert {'path': 'aux.py', 'reason': 'nonportable_path'} in provenance['excluded_files']
        assert {'path': 'trailing.', 'reason': 'nonportable_path'} in provenance['excluded_files']
        assert provenance['coverage'] == 'partial'
        assert {'old_path': '', 'new_path': 'aux.py', 'status': 'added',
                'reason': 'nonportable_path'} in provenance['excluded_changes']
        assert 'aux.py' not in patch


@pytest.mark.parametrize('name', ['ctl\x01.py', '.GIT'])
def test_escaping_or_control_paths_abort_capture(repository, name):
    from daddy_reviews.git_review_scope import committed_scope
    root, base, head = repository
    blob = git(root, 'rev-parse', head + ':app.py')
    sub = _git_input(root, ['mktree'], f'100644 blob {blob}\tconfig\n')
    entry = (('040000', 'tree', sub, name) if name == '.GIT'
             else ('100644', 'blob', blob, name))
    commit = _commit_tree(root, head, [('100644', 'blob', blob, 'app.py'), entry])
    with pytest.raises(DiffError, match='Unsafe'):
        with committed_scope(root, base, commit):
            pytest.fail('Unsafe path reached materialization')


def test_sha256_repositories_are_supported(tmp_path):
    try:
        git(tmp_path, 'init', '-q', '--object-format=sha256')
    except subprocess.CalledProcessError:
        pytest.skip('Git lacks SHA-256 object format support')
    git(tmp_path, 'commit', '--allow-empty', '-qm', 'test: base')
    base = git(tmp_path, 'rev-parse', 'HEAD')
    (tmp_path / 'app.py').write_text(BUG)
    git(tmp_path, 'add', '.')
    git(tmp_path, 'commit', '-qm', 'test: regression')
    result = _clean_review(tmp_path, base, 'HEAD')
    assert len(result['provenance']['head_commit']) == 64
    assert len(result['findings']) == 1


def _algorithm_sensitive_repository(root):
    git(root, 'init', '-q')
    (root / 'app.py').write_text('\ny = 2\npass\nx = 1\nx = 1\ntry:\n    raise ValueError()\n'
                                 'except Exception:\n    pass\nx = 1\n\n')
    git(root, 'add', '.')
    git(root, 'commit', '-qm', 'test: base')
    base = git(root, 'rev-parse', 'HEAD')
    (root / 'app.py').write_text('try:\n    raise ValueError()\nexcept Exception:\n    pass\nx = 1\n'
                                 'try:\n    raise ValueError()\nexcept Exception:\n    pass\ny = 2\n'
                                 'x = 1\nx = 1\npass\npass\n')
    git(root, 'add', '.')
    git(root, 'commit', '-qm', 'test: head')
    return base


@pytest.mark.parametrize('local', ['algorithm', 'driver', 'order', 'abbrev', 'xfuncname', 'precompose'])
def test_repository_local_state_cannot_change_patch_or_findings(tmp_path, local):
    base = _algorithm_sensitive_repository(tmp_path)
    clean = _clean_review(tmp_path, base, 'HEAD')
    info = tmp_path / '.git' / 'info'
    info.mkdir(exist_ok=True)
    if local == 'algorithm':
        git(tmp_path, 'config', 'diff.algorithm', 'histogram')
        git(tmp_path, 'config', 'diff.interHunkContext', '10')
    elif local == 'driver':
        (info / 'attributes').write_text('*.py diff=alg\n')
        git(tmp_path, 'config', 'diff.alg.algorithm', 'histogram')
    elif local == 'order':
        (tmp_path / 'order').write_text('*.py\n')
        git(tmp_path, 'config', 'diff.orderFile', str(tmp_path / 'order'))
        git(tmp_path, 'config', 'diff.renameLimit', '1')
    elif local == 'abbrev':
        git(tmp_path, 'config', 'core.abbrev', '7')
    elif local == 'xfuncname':
        (info / 'attributes').write_text('*.py diff=fn\n')
        git(tmp_path, 'config', 'diff.fn.xfuncname', '^(.*)$')
    else:
        git(tmp_path, 'config', 'core.precomposeUnicode', 'true')
    changed = _clean_review(tmp_path, base, 'HEAD')
    assert changed['findings'] == clean['findings']
    assert changed['files'] == clean['files']
    assert changed['provenance']['patch_sha256'] == clean['provenance']['patch_sha256']
    assert changed['provenance']['review_id'] == clean['provenance']['review_id']


def test_algorithm_is_pinned_to_reviewable_lines(tmp_path):
    base = _algorithm_sensitive_repository(tmp_path)
    git(tmp_path, 'config', 'diff.algorithm', 'histogram')
    result = _clean_review(tmp_path, base, 'HEAD')
    assert [row['line'] for row in result['findings']] == [4]


def test_info_grafts_cannot_change_merge_base(repository):
    root, base, head = repository
    git(root, 'checkout', '-q', '-b', 'side', base)
    (root / 'side.py').write_text('S = 1\n')
    git(root, 'add', '.')
    git(root, 'commit', '-qm', 'test: side')
    side = git(root, 'rev-parse', 'HEAD')
    (root / '.git' / 'info').mkdir(exist_ok=True)
    (root / '.git' / 'info' / 'grafts').write_text(f'{head} {side}\n')
    result = _clean_review(root, side, head)
    assert result['provenance']['merge_base_commit'] == base
    assert [row['new_path'] for row in result['files']] == ['app.py']


@pytest.mark.parametrize('direction', ['file_to_directory', 'directory_to_file'])
def test_file_directory_transitions_do_not_leak_excluded_changes(tmp_path, direction):
    git(tmp_path, 'init', '-q')
    directory = tmp_path / 'x'

    def make_directory():
        directory.mkdir()
        (directory / 'link').symlink_to('/etc/passwd')
        (directory / 'legacy.py').write_bytes('caf\xe9 = 1\n'.encode('latin-1'))
        (directory / 'ok.py').write_text(BUG)

    if direction == 'file_to_directory':
        directory.write_text('a = 1\n')
    else:
        make_directory()
    git(tmp_path, 'add', '-A')
    git(tmp_path, 'commit', '-qm', 'test: before')
    base = git(tmp_path, 'rev-parse', 'HEAD')
    git(tmp_path, 'rm', '-rq', 'x')
    if direction == 'file_to_directory':
        make_directory()
    else:
        directory.write_text(BUG)
    git(tmp_path, 'add', '-A')
    git(tmp_path, 'commit', '-qm', 'test: after')
    from daddy_reviews.git_review_scope import committed_scope
    with committed_scope(tmp_path, base) as (_, patch, provenance):
        assert '/etc/passwd' not in patch
        assert 'caf' not in patch
        reasons = {(row['old_path'] or row['new_path'], row['reason'])
                   for row in provenance['excluded_changes']}
        assert ('x/link', 'symlink') in reasons
        assert ('x/legacy.py', 'binary_or_non_utf8') in reasons
        assert provenance['coverage'] == 'partial'
        from daddy_reviews.diff import parse_diff
        touched = {path for item in parse_diff(patch) for path in (item.old_path, item.new_path)}
        assert touched - {''} == {'x', 'x/ok.py'}


def test_nfd_committed_path_reviews_with_precompose_enabled(tmp_path):
    import unicodedata
    git(tmp_path, 'init', '-q')
    git(tmp_path, 'config', 'core.precomposeUnicode', 'false')
    git(tmp_path, 'commit', '--allow-empty', '-qm', 'test: base')
    base = git(tmp_path, 'rev-parse', 'HEAD')
    blob = _git_input(tmp_path, ['hash-object', '-w', '--stdin'], BUG)
    name = unicodedata.normalize('NFD', 'café.py')
    commit = _commit_tree(tmp_path, base, [('100644', 'blob', blob, name)])
    git(tmp_path, 'config', 'core.precomposeUnicode', 'true')
    result = _clean_review(tmp_path, base, commit)
    assert [row['new_path'] for row in result['files']] == [name]
    assert len(result['findings']) == 1


@pytest.mark.parametrize('names', [
    ('ΐ.py', 'Ϊ́.py'),
    ('dup.py', 'dup.py'),
])
def test_canonical_and_duplicate_collisions_are_excluded(repository, names):
    from daddy_reviews.git_review_scope import committed_scope
    root, base, head = repository
    blob = git(root, 'rev-parse', head + ':app.py')
    try:
        commit = _commit_tree(root, head, [('100644', 'blob', blob, 'app.py')]
                              + [('100644', 'blob', blob, name) for name in names])
    except subprocess.CalledProcessError:
        pytest.skip('Git refuses this crafted tree')
    with committed_scope(root, base, commit) as (source, _, provenance):
        collided = {row['path'] for row in provenance['excluded_files'] if row['reason'] == 'path_collision'}
        assert collided == set(names)
        assert (source / 'app.py').read_text() == BUG


def test_file_and_directory_with_same_name_collide(repository):
    from daddy_reviews.git_review_scope import committed_scope
    root, base, head = repository
    blob = git(root, 'rev-parse', head + ':app.py')
    sub = _git_input(root, ['mktree'], f'100644 blob {blob}\tinner.py\n')
    try:
        commit = _commit_tree(root, head, [('100644', 'blob', blob, 'app.py'),
                                           ('100644', 'blob', blob, 'pkg'),
                                           ('040000', 'tree', sub, 'pkg')])
    except subprocess.CalledProcessError:
        pytest.skip('Git refuses this crafted tree')
    with committed_scope(root, base, commit) as (_, _, provenance):
        collided = {row['path'] for row in provenance['excluded_files'] if row['reason'] == 'path_collision'}
        assert collided == {'pkg', 'pkg/inner.py'}


def test_overlong_path_component_is_nonportable(repository):
    from daddy_reviews.git_review_scope import committed_scope
    root, base, head = repository
    blob = git(root, 'rev-parse', head + ':app.py')
    name = 'n' * 300 + '.py'
    commit = _commit_tree(root, head, [('100644', 'blob', blob, 'app.py'), ('100644', 'blob', blob, name)])
    with committed_scope(root, base, commit) as (_, _, provenance):
        assert {'path': name, 'reason': 'nonportable_path'} in provenance['excluded_files']


def test_patch_completeness_guard_rejects_missing_sections(repository, monkeypatch):
    from daddy_reviews import git_review_scope as scopes
    monkeypatch.setattr(scopes, '_section', lambda change, hunks: '')
    with pytest.raises(DiffError, match='does not match classified'):
        with scopes.committed_scope(repository[0], repository[1]):
            pytest.fail('Incomplete patch reached review')


def test_shallow_history_fails_closed(repository, tmp_path):
    from daddy_reviews.git_review_scope import committed_scope
    root, base, head = repository
    clone = tmp_path / 'shallow'
    git(tmp_path, 'clone', '-q', '--depth', '1', root.as_uri(), str(clone))
    with pytest.raises(DiffError):
        with committed_scope(clone, base, 'HEAD'):
            pytest.fail('Shallow boundary reached review')


def _tamper_commit_graph(root, commit, tree):
    """Point one commit's commit-graph tree entry elsewhere (local derived cache only)."""
    import struct
    git(root, 'commit-graph', 'write', '--reachable')
    graph = root / '.git' / 'objects' / 'info' / 'commit-graph'
    commit, tree = bytes.fromhex(commit), bytes.fromhex(tree)
    data = bytearray(graph.read_bytes())
    assert data[:4] == b'CGPH'
    chunks = {bytes(data[8 + 12 * i:12 + 12 * i]): struct.unpack('>Q', data[12 + 12 * i:20 + 12 * i])[0]
              for i in range(data[6] + 1)}
    width = len(commit)
    count = (chunks[b'CDAT'] - chunks[b'OIDL']) // width
    oids = [bytes(data[chunks[b'OIDL'] + i * width:chunks[b'OIDL'] + (i + 1) * width]) for i in range(count)]
    position = chunks[b'CDAT'] + oids.index(commit) * (width + 16)
    graph.chmod(0o644)
    data[position:position + width] = tree
    graph.write_bytes(bytes(data))


def test_commit_graph_cache_cannot_hide_committed_changes(repository):
    root, base, head = repository
    clean = _clean_review(root, base, head)
    _tamper_commit_graph(root, head, git(root, 'rev-parse', base + '^{tree}'))
    assert git(root, 'diff', '--stat', base, head) == ''  # plain Git is fooled
    tampered = _clean_review(root, base, head)
    assert tampered['findings'] == clean['findings']
    assert tampered['provenance']['patch_sha256'] == clean['provenance']['patch_sha256']


def test_deep_alternates_chain_is_flattened(tmp_path):
    from daddy_reviews.git_review_scope import committed_scope
    origin = tmp_path / 'r0'
    git(tmp_path, 'init', '-q', str(origin))
    git(origin, 'commit', '--allow-empty', '-qm', 'test: base')
    base = git(origin, 'rev-parse', 'HEAD')
    (origin / 'app.py').write_text(BUG)
    git(origin, 'add', '.')
    git(origin, 'commit', '-qm', 'test: regression')
    head = git(origin, 'rev-parse', 'HEAD')
    for index in range(1, 7):
        repo = tmp_path / f'r{index}'
        git(tmp_path, 'init', '-q', str(repo))
        (repo / '.git' / 'objects' / 'info' / 'alternates').write_text(f'../../../r{index - 1}/.git/objects\n')
    target = tmp_path / 'r6'
    assert git(target, 'cat-file', '-t', head) == 'commit'
    with committed_scope(target, base, head) as (source, patch, _):
        assert (source / 'app.py').read_text() == BUG
        assert 'committed_only' in patch


def test_batched_blob_diffs_match_single_pair_diffs(tmp_path):
    import random
    from daddy_reviews import git_review_scope as scopes
    git(tmp_path, 'init', '-q')
    rng = random.Random(9)
    words = ['a', 'b', '', '    pass', 'def f():', '}', '{', 'x = 1', '\\ no', '@@ -1 +1 @@', 'diff --git a/x b/x']
    pairs = []
    for index in range(120):
        lines = [rng.choice(words) for _ in range(rng.randint(0, 30))]
        edited = list(lines)
        for _ in range(rng.randint(1, 6)):
            position = rng.randint(0, len(edited))
            if edited and rng.random() < 0.5:
                edited.pop(min(position, len(edited) - 1))
            else:
                edited.insert(position, rng.choice(words))
        old = '\n'.join(lines) + ('\n' if rng.random() < 0.7 else '')
        new = '\n'.join(edited) + ('\n' if rng.random() < 0.7 else '')
        if old == new:
            new += 'tail\n'
        oids = [subprocess.run(['git', '-C', str(tmp_path), 'hash-object', '-w', '--stdin'], input=text,
                               capture_output=True, text=True, check=True).stdout.strip() for text in (old, new)]
        pairs.append(tuple(oids))
    deadline = scopes.monotonic() + 60
    with scopes._object_repository(tmp_path, 40, deadline) as repo:
        batched = scopes._batch_hunks(repo, pairs, deadline)
        single = {index: single_pair_hunks(scopes, repo, pair, deadline) for index, pair in enumerate(pairs)}
    assert batched == single


def single_pair_hunks(scopes, repo, pair, deadline):
    """Oracle: Git's own blob-to-blob diff of one pair, function context stripped."""
    output = scopes._git(repo, ['--attr-source=' + scopes.EMPTY_TREES[40], 'diff', *scopes.DIFF_OPTIONS,
                                *pair], scopes.MAX_PATCH_BYTES, deadline)
    lines = output.decode('utf-8').split('\n')
    if lines and lines[-1] == '':
        lines.pop()
    return scopes._hunks_from(lines)


def test_oversized_diff_batches_are_bisected_and_single_overflows_disclosed(tmp_path):
    from daddy_reviews import git_review_scope as scopes
    git(tmp_path, 'init', '-q')
    texts = [('a\n' * 50, 'b\n' * 50), ('x\n', 'y\n'), ('1\n', '2\n'), ('p\n' * 400, 'q\n' * 400)]
    pairs = [tuple(subprocess.run(['git', '-C', str(tmp_path), 'hash-object', '-w', '--stdin'], input=t,
                                  capture_output=True, text=True, check=True).stdout.strip() for t in pair)
             for pair in texts]
    deadline = scopes.monotonic() + 60
    with scopes._object_repository(tmp_path, 40, deadline) as repo:
        found = scopes._batch_hunks(repo, pairs, deadline, limit=1500)
        assert found[3] == 'patch_size_limit'
        assert {i: found[i] for i in (0, 1, 2)} == {
            i: single_pair_hunks(scopes, repo, pairs[i], deadline) for i in (0, 1, 2)}


def test_slow_diffs_are_bisected_and_disclosed_not_fatal(tmp_path, monkeypatch):
    from daddy_reviews import git_review_scope as scopes
    git(tmp_path, 'init', '-q')
    pairs = [tuple(subprocess.run(['git', '-C', str(tmp_path), 'hash-object', '-w', '--stdin'], input=t,
                                  capture_output=True, text=True, check=True).stdout.strip() for t in pair)
             for pair in (('a\n', 'b\n'), ('slow\n', 'slower\n'), ('c\n', 'd\n'))]
    original = scopes._diff_trees

    def slow_for_one(repo, chunk, deadline, limit):
        if any(index == 1 for index, _ in chunk):
            raise scopes._Timeout('simulated slow diff')
        return original(repo, chunk, deadline, limit)
    monkeypatch.setattr(scopes, '_diff_trees', slow_for_one)
    deadline = scopes.monotonic() + 60
    with scopes._object_repository(tmp_path, 40, deadline) as repo:
        found = scopes._batch_hunks(repo, pairs, deadline)
        assert found[1] == 'diff_time_limit'
        assert isinstance(found[0], list) and isinstance(found[2], list)
        stopped = scopes._batch_hunks(repo, pairs, deadline, stop=scopes.monotonic() - 1)
        assert set(stopped.values()) == {'diff_time_limit'}
