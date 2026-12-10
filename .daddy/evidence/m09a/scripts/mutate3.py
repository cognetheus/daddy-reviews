"""Round three: undo each fix for wf_5bb7a47c-1d1 findings; a regression test must fail."""
import os, shutil, subprocess, sys
from pathlib import Path
G, R, B = 'src/daddy_reviews/git_review_scope.py', 'src/daddy_reviews/review_scope.py', 'scripts/claude_review.py'
MUTATIONS = [
    ('untracked exclusions are changes', R, "            excluded_changes = sorted(excluded_changes + extra.pop('_excluded_changes', []),",
     "            extra.pop('_excluded_changes', []); excluded_changes = sorted(excluded_changes,", 'cannot_be_captured'),
    ('octal quoting of raw bytes', G, "    raw = path if isinstance(path, bytes) else path.encode('utf-8')",
     "    raw = (path.decode('utf-8', 'backslashreplace') if isinstance(path, bytes) else path).encode('utf-8')", 'octal_quoting or quote_raw_bytes'),
    ('batched EOL lookups', R, "                    if state == 'lookup':\n                        deferred.append((path, mode, data, entry, path in entry_paths))\n                        continue\n",
     "                    if state == 'lookup':\n                        state = data.replace(b'\\r\\n', b'\\n') if b'\\r' not in objects._read_blobs(repo, [entry[2]], deadline)[entry[2]] else None\n", 'one_batch'),
    ('EOL list in identity', R, "                                 'eol_normalized_files': extra.get('eol_normalized_files', [])})", "                                 })", 'line_ending_only_edit'),
    ('windows sized to budget', G, "                if len(window) >= DIFF_BATCH or (window and planned > min(2 * (MAX_PATCH_BYTES - used),",
     "                if len(window) >= DIFF_BATCH or (False and min(2 * (MAX_PATCH_BYTES - used),", 'remaining_patch_budget'),
    ('diff work cap', G, "                               or work + weight(change) > 4 * MAX_PATCH_BYTES)", "                               or False)", 'remaining_patch_budget'),
    ('snapshot-bytes budget', G, "            charge = [change['new_oid']] if change['status'] != 'deleted' else sides", "            charge = sides", 'only_snapshot_bytes'),
    ('size within class', G, "    return (rank, size, change['new_path'] or change['old_path'], change['old_path'])",
     "    return (rank, 0, change['new_path'] or change['old_path'], change['old_path'])", 'small_edits_outrank or admitted_before_a_large'),
    ('later signals ignored', B, "    for number in SIGNALS:\n        signal.signal(number, signal.SIG_IGN)\n    raise ReviewAbstention", "    raise ReviewAbstention", 'ignores_later_signals'),
    ('release if output fails', B, "        if snapshot:  # the snapshot was never announced; do not leave it behind", "        if False:", 'output_is_interrupted'),
    ('early marker', R, "        _write_record(directory, marker)\n", "", 'sweepable_marker'),
    ('incomplete never verifies', R, "    if record.get('state', 'complete') != 'complete':", "    if False:", 'never_verifies'),
    ('identity comparison of record path', R, "        return os.path.samefile(recorded, directory)", "        return recorded == os.path.realpath(directory)", 'another_spelling'),
    ('materialize repository check', R, "    _require_repository(root)\n    try:\n        top = _toplevel(root, deadline)", "    try:\n        top = _toplevel(root, deadline)", 'explains_non_repositories'),
    ('bare committed materialize', R, "        top = None  # bare repository: committed scopes need no worktree", "        raise", 'bare_repositories'),
    ('no duplicate exclusion', R, "                    if path not in excluded_paths:\n                        excluded.append({'path': path, 'reason': 'changed_during_capture'})",
     "                    if True:\n                        excluded.append({'path': path, 'reason': 'changed_during_capture'})", 'listed_once'),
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
