"""Round two: undo each fix for wf_688ae16c-e58 findings; its regression test must fail."""
import os, shutil, subprocess, sys
from pathlib import Path
G, R, B = 'src/daddy_reviews/git_review_scope.py', 'src/daddy_reviews/review_scope.py', 'scripts/claude_review.py'
MUTATIONS = [
    ('patch read as bytes', R, "read_bytes().decode('utf-8')\n    return directory", "read_text(encoding='utf-8')\n    return directory", 'lone_carriage'),
    ('excluded-only is evidence', B, 'if not patch and provenance["excluded_changes"]:', 'if False:', 'all_excluded'),
    ('intent-to-add skipped', R, "        elif path not in intent:", "        else:", 'intent_to_add'),
    ('safe-autocrlf rule', R, "            if entry[2] in indexed and b'\\r' not in indexed[entry[2]]:", "            if False:", 'attribute_driven'),
    ('core.symlinks=false', R, "and not symlinks and entry is not None", "and False and entry is not None", 'checked_out_as_files'),
    ('excluded files normalized', R, "if (entry is not None and oid != entry[2] and", "if (False and", 'unchanged_excluded'),
    ('untracked unsafe disclosed', R, "                if raw_path in tracked:\n                    raise\n", "                raise\n", 'unsafe_names'),
    ('head rejected', R, "    if head != 'HEAD':\n        raise DiffError(f'{mode} scope always", "    if False:\n        raise DiffError(f'{mode} scope always", 'explicit_head'),
    ('repository check', R, "    _require_repository(root)\n    if mode in", "    if mode in", 'specific_errors'),
    ('edits outrank additions', G, "    rank = 0 if change['status'] != 'added' else 2 if change.get('untracked') else 1", "    rank = 0", 'outrank'),
    ('patch after materialization', G, "            excluded += unreadable\n            patch, excluded_changes, excluded_digest = _textual_patch(\n                repo, changes, deadline, {row['path']: row['reason'] for row in excluded})",
     "            patch, excluded_changes, excluded_digest = _textual_patch(\n                repo, changes, deadline, {row['path']: row['reason'] for row in excluded})\n            excluded += unreadable", 'never_cites or duplicate_content'),
    ('negligible room stops admission', G, "        if MAX_PATCH_BYTES - used < max(256, MAX_PATCH_BYTES // 1000) or (", "        if False or (", 'exhausted_patch'),
    ('unlock children', R, "                if not os.path.islink(child):\n                    os.chmod(child, 0o700)", "                pass", 'unreadable_directories'),
    ('SIGTERM release', B, '        signal.signal(number, _terminate)', '        pass', 'when_terminated'),
    ('sweep age threshold', R, "    old = lambda path: now - path.lstat().st_mtime >= older_than_seconds", "    old = lambda path: True", 'sweep_releases_only_old'),
    ('PuTTY content', G, "\n                         rb'|PuTTY-User-Key-File-[0-9]+:'", "", 'putty'),
    ('excluded objects in review_id', R, "                               'excluded_objects': excluded_digest})", "                               })", 'excluded_file_changes'),
    ('scratch outside worktree', G, "    if top and not _within(temp, top):\n        return None", "    return None", 'inside_worktree_is_never'),
    ('identity containment', R, "    if top is not None and objects._within(directory, top) and not objects._within(directory, git_dir):",
     "    real = Path(os.path.realpath(directory))\n    if top is not None and real.is_relative_to(top) and not real.is_relative_to(git_dir):", 'case_variant'),
    ('bisect on overflow', G, "            if len(chunk) > 1:\n                run(chunk[:len(chunk) // 2])\n                run(chunk[len(chunk) // 2:])", "            if False:\n                pass", 'bisected'),
]
survivors = 0
for name, file, old, new, selector in MUTATIONS:
    path = Path(file); text = path.read_text()
    assert text.count(old) == 1, name
    path.write_text(text.replace(old, new))
    for cache in list(Path('src').rglob('__pycache__')) + list(Path('scripts').rglob('__pycache__')):
        shutil.rmtree(cache)
    try:
        run = subprocess.run([sys.executable, '-m', 'pytest', '-q', '-p', 'no:cacheprovider',
                              'tests/test_review_scopes.py', 'tests/test_committed_review_scope.py', '-k', selector],
                             capture_output=True, text=True, env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'})
    finally:
        path.write_text(text)
    tail = run.stdout.strip().splitlines()[-1]
    killed = ' failed' in tail
    survivors += not killed
    print(f'{"KILLED" if killed else "SURVIVED"} | {name} | -k {selector!r} | {tail}')
print('# surviving mutations:', survivors)
sys.exit(1 if survivors else 0)
