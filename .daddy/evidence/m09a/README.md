# M09A.2 scope engine evidence (slice A)

Base `ca679d9`; [contract](../../M09A_SCOPE_CONTRACT.md); ADR-015/016. Requirements DR-001, DR-002, DS-012, DS-013; test gates T01/T18. Run from the repository root with the project `.venv`. Scripts are in `scripts/`, and each log records its command and exit status. These logs show scope capture and snapshot lifecycle behaviour only. They make no claim about native review quality: that is M09A.3–5 and gate G1.

| Evidence | Command / observation | Result |
|---|---|---|
| Independent review round 1 | Workflow wf_4a894aaa-ab5 over the first slice-A draft | 21 confirmed defects with reproductions (2 high: deleted/renamed secrets in the patch; working capture following symlinked parents) |
| Independent review round 2 | Workflow wf_688ae16c-e58: recheck of all 21 plus fresh lenses, two skeptics per new claim | 10 fixed, 11 partly fixed; 8 new confirmed (2 high: lone-CR patch corruption in `load_scope`; `no_changes` when every change was excluded), 6 refuted |
| Independent review round 3 | Workflow wf_5bb7a47c-1d1: recheck of 34 round-two items plus fresh lenses on round-two code | 11 new confirmed (1 high: untracked unsafe names or nested repositories reported as `no_changes`); residuals either fixed or recorded as accepted limitations in the contract |
| Independent review round 4 | Workflow wf_acb8726a-b05: fresh lenses on the round-three fixes only | 8 confirmed (materialization ignored priority; unbounded diff time and fatal timeouts; uncapturable tracked file also listed as untracked; deferred CRLF files materialized last; noisy `eol_normalized_files`; oversized/unchanged indexed blobs read for EOL lookups; root inside `.git` skipped containment; interrupted cleanup or marker writes left unsweepable directories); all fixed with regression tests |
| slice-a-fix-mutations.log | `scripts/mutate.py`: undoes each round-one fix on the final code | 12/12 mutations make a regression test fail, exit 0 |
| slice-a-round2-mutations.log | `scripts/mutate2.py`: undoes each round-two fix | 20/20 caught, exit 0 |
| slice-a-round3-mutations.log | `scripts/mutate3.py`: undoes each round-three fix | 16/16 caught, exit 0 |
| slice-a-round4-mutations.log | `scripts/mutate4.py`: undoes each round-four fix | 16/16 caught, exit 0 (all four rounds re-run on the final code: 64/64) |
| slice-a-batched-diff-fuzz.log | `scripts/fuzz_batch.py`: 1,500 random blob pairs, batch sizes 1/7/64/2000, three output limits with bisection; oracle is Git's single-pair diff | 0 mismatches, 0 disclosed single-pair limits, exit 0 |
| slice-a-large-commit-perf.log | `scripts/perf.py`: N full rewrites, and 85 heavily reordered ~756 KB files, commit mode | 4,000 rewrites in 1.4 s (was 50.7 s); 12,000 in 3.1 s (was a 120 s timeout); 85 reordered files in 3.1 s (was a 120 s timeout at ~1.1 GB); overflow disclosed as `patch_size_limit` |
| slice-a-fix-scope-tests.log | `.venv/bin/python -m pytest -q -p no:cacheprovider tests/test_review_scopes.py tests/test_committed_review_scope.py` | 203 passed, 1 skipped (APFS refuses non-UTF-8 names), exit 0 |
| slice-a-fix-full-suite.log | `.venv/bin/python -m pytest -q -p no:cacheprovider` | **1009 passed/7 skipped**, exit 0 (five optional Roslyn, one trusted-binary path, one APFS non-UTF-8 name) |
| slice-a-py39-bridge-smoke.log | `/usr/bin/python3` 3.9.6: bridge `--materialize` on a fixture with untracked `a.py` and `Icon\r`, then `scope-verify`, `scope-release`, a bad `--scope`, `scope-sweep` | evidence generated, partial, with `"Icon\r"` disclosed by its quoted name; verified; released; JSON abstention with exit 2; sweep released nothing |

Red runs: slice-A code was never committed before the fixes, so no pre-fix red log exists. Sensitivity is shown by mutation instead: each fix is reverted on the final code and its regression test must fail. Collection errors and empty selections do not count.

Not run: a Windows host; a real `core.autocrlf` system config (simulated through the CRLF and attribute fixtures); a Linux file system that accepts non-UTF-8 names (that test skips on APFS); native Claude Code agents reading the snapshots (M09A.3).
