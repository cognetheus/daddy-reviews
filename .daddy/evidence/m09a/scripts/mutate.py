"""Undo one slice-A fix at a time and show its regression test fails."""
import os, shutil, subprocess, sys
from pathlib import Path
MUTATIONS = [
    ('old-path secret policy', 'src/daddy_reviews/git_review_scope.py',
     "reason = (tree_exclusions.get(change['new_path']) or tree_exclusions.get(change['old_path'])\n                  or _path_reason(change['old_path']) or _path_reason(change['new_path'])",
     "reason = (tree_exclusions.get(change['new_path'])", 'deleted_and_renamed_away'),
    ('private-key content sniff', 'src/daddy_reviews/git_review_scope.py',
     "return PRIVATE_KEY.search(raw) is not None", "return False", 'private_key_content'),
    ('no-follow parent walk', 'src/daddy_reviews/review_scope.py',
     "_DIR_FLAGS = (os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0) | getattr(os, 'O_NOFOLLOW', 0)",
     "_DIR_FLAGS = (os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0)", 'symlinked_parent'),
    ('skip-worktree from index', 'src/daddy_reviews/review_scope.py',
     "if entry is not None and entry[0] == 'S':", "if False:", 'sparse_checkout'),
    ('eol normalization', 'src/daddy_reviews/review_scope.py',
     "    normalized = data.replace(b'\\r\\n', b'\\n')\n    if _blob_oid", "    return data\n    if _blob_oid", 'line_endings or autocrlf'),
    ('index gitlink oid', 'src/daddy_reviews/review_scope.py',
     "rows.append((path, '160000', 'commit', entry[2], 0))", "rows.append((path, '160000', 'commit', '0' * length, 0))", 'clean_submodule'),
    ('scope_dir binding', 'src/daddy_reviews/review_scope.py',
     "            or not _same_directory(record.get('scope_dir'), directory)):", "            ):", 'copied_scope'),
    ('marker removed last', 'src/daddy_reviews/review_scope.py',
     "        for name in sorted(os.listdir(directory)):\n            if name == 'scope.json':\n                continue\n",
     "        shutil.rmtree(directory); return\n        for name in sorted(os.listdir(directory)):\n            if name == 'scope.json':\n                continue\n", 'interrupted_release'),
    ('created-path location check', 'src/daddy_reviews/review_scope.py',
     "        _refuse_inside(directory, top, git_dir)\n        os.chmod", "        os.chmod", 'inside_worktree or case_variant or parent_swap'),
    ('bridge no_changes release', 'scripts/claude_review.py',
     "                release_scope(Path(persisted[\"scope_dir\"]))\n                persisted = None\n",
     "                pass\n", 'no_changes_leaves_no_snapshot'),
    ('batched diff', 'src/daddy_reviews/git_review_scope.py',
     "DIFF_BATCH = 2000", "DIFF_BATCH = 1", 'one_git_process'),
    ('root commit', 'src/daddy_reviews/review_scope.py',
     "        if mode == 'commit' and _is_root(root, head):", "        if False:", 'root_commit'),
]
failures = 0
for name, file, old, new, selector in MUTATIONS:
    path = Path(file); text = path.read_text()
    assert text.count(old) == 1, name
    path.write_text(text.replace(old, new))
    for cache in Path('src').rglob('__pycache__'):
        shutil.rmtree(cache)
    try:
        run = subprocess.run([sys.executable, '-m', 'pytest', '-q', '-p', 'no:cacheprovider',
                              'tests/test_review_scopes.py', '-k', selector], capture_output=True, text=True,
                             env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'})
    finally:
        path.write_text(text)
    tail = run.stdout.strip().splitlines()[-1]
    killed = ' failed' in tail
    failures += not killed
    print(f'{"KILLED" if killed else "SURVIVED"} | {name} | -k {selector!r} | {tail}')
print('# surviving mutations:', failures)
sys.exit(1 if failures else 0)
