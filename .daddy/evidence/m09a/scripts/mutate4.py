"""Round four: undo each fix for wf_acb8726a-b05 findings; a regression test must fail."""
import os, shutil, subprocess, sys
from pathlib import Path
G, R, C = 'src/daddy_reviews/git_review_scope.py', 'src/daddy_reviews/review_scope.py', 'src/daddy_reviews/cli.py'
MUTATIONS = [
    ('staged materialization priority', R, "    files, more = objects._materialize_blobs(repo, objects._materialization_order(entries, changes),",
     "    files, more = objects._materialize_blobs(repo, entries,", 'budget_serves_changes'),
    ('working materialization priority', R, "objects._materialization_order(staged, changes_now),", "staged,", 'budget_serves_changes'),
    ('committed materialization priority', G, "            entries = _materialization_order(entries, changes)\n", "", 'prefers_small_edits'),
    ('diff timeouts bisected', G, "        except (_OutputLimit, _Timeout) as exc:", "        except _OutputLimit as exc:", 'slow_diffs'),
    ('diff time stop', G, "        if stop is not None and monotonic() >= stop:", "        if False:", 'slow_diffs or exhausted_diff_time'),
    ('diff time share', G, "    diff_stop = monotonic() + SCOPE_TIMEOUT * DIFF_SHARE", "    diff_stop = None", 'exhausted_diff_time'),
    ('uncapturable filter', R, "    uncapturable = [row for row in extra_excluded if row['reason'] in ('unsafe_path', 'nested_repository')]",
     "    uncapturable = list(extra_excluded)", 'unreadable_tracked'),
    ('touched-only EOL disclosure', R, "            return recorded is None or info is None or (recorded[0], recorded[1], recorded[2]) != (",
     "            return True or (recorded[0], recorded[1], recorded[2]) != (", 'clean_autocrlf'),
    ('unchanged CRLF needs no lookup', R, "    if _blob_oid(data, length) == entry[2]:\n        return None  # committed with CRLF and unchanged\n", "", 'crlf_committed'),
    ('oversized indexed blobs unread', R, "if sizes[oid] <= objects.MAX_FILE_BYTES]", "]", 'oversized_indexed'),
    ('refuse inside .git', R, "        if bare.strip() != 'true':", "        if False:", 'inside_the_git'),
    ('atomic record', R, "    staging = directory / 'scope.json.tmp'", "    staging = directory / 'scope.json'", 'previous_marker'),
    ('sweep empty dirs', R, "                        and directory.is_dir() and not any(directory.iterdir())):", "                        and False):", 'sweepable'),
    ('sweep scratch', R, "                    objects._discard(directory)\n                    scratch.append(str(directory))", "                    pass", 'sweepable'),
    ('signals deferred', G, "    previous = signal.pthread_sigmask(signal.SIG_BLOCK, held)", "    previous = signal.pthread_sigmask(signal.SIG_BLOCK, [])", 'deferred_until'),
    ('CLI signal hook', C, "        _terminate_on_signals()\n        try:\n            data=materialize_scope(", "        try:\n            data=materialize_scope(", 'termination_into_cleanup'),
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
