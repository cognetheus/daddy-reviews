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


def test_committed_scope_reads_raw_blobs_without_filters(repository, capsys):
    root, base, _ = repository
    marker = root / 'filter-executed'
    (root / '.gitattributes').write_text('*.py filter=poison diff=poison\n')
    git(root, 'add', '.gitattributes')
    git(root, 'commit', '-qm', 'test: attributes')
    git(root, 'config', 'filter.poison.smudge', f'touch {marker}')
    git(root, 'config', 'diff.poison.textconv', f'touch {marker}')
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


@pytest.mark.parametrize('limit', ['MAX_FILES', 'MAX_SOURCE_BYTES', 'MAX_TREE_BYTES'])
def test_committed_scope_enforces_capture_limits(repository, monkeypatch, limit):
    from daddy_reviews import git_review_scope as scopes
    monkeypatch.setattr(scopes, limit, 0)
    with pytest.raises(DiffError, match='limit'):
        with scopes.committed_scope(repository[0], repository[1]):
            pytest.fail('Exceeded limit reached source review')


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


def test_case_colliding_directories_fail_before_materialization(repository):
    from daddy_reviews.git_review_scope import committed_scope
    root, base, head = repository
    blob = git(root, 'rev-parse', head + ':app.py')
    lower = _git_input(root, ['mktree'], f'100644 blob {blob}\ta.py\n')
    upper = _git_input(root, ['mktree'], f'100644 blob {blob}\tb.py\n')
    tree = _git_input(root, ['mktree'], f'040000 tree {lower}\tsrc\n040000 tree {upper}\tSRC\n')
    commit = _git_input(root, ['commit-tree', tree, '-p', head], 'test: conflicting directories\n')
    with pytest.raises(DiffError, match='colliding'):
        with committed_scope(root, base, commit):
            pytest.fail('Colliding path reached source review')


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
    with scopes.committed_scope(root, base, 'review-target') as (source, _, provenance):
        assert provenance['head_commit'] == head
        assert (source / 'app.py').read_text() == BUG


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
