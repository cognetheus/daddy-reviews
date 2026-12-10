# M02 cache output contract evidence

Source baseline: `2e286379b12f100158a854cc5c1254dffc77ef7e`; working changes are `cache_io.py`, two cache integrations and regression tests. Requirement DS-012, test gate T18, audit finding AUD-002. No source-graph/index redesign.

| ID | Command / trace | Observed result |
|---|---|---|
| EVD-M02-C01 | `.venv/bin/python -m pytest -q tests/test_cache_destinations.py` | `cache-red.log`: 14 failed/2 passed before fix; unrelated data, corruption and staging edits overwritten. |
| EVD-M02-C02 | Same test file, `-k project_manifest` | `cache-manifest-red.log`: 2 failed; valid-looking cache data at OpenAPI path incorrectly usable. |
| EVD-M02-C03 | Same test file, `-k 'marker_alone or special_file or atomic_publication or without_fchmod'` | `cache-review-red.log`: 6 failed/2 passed; FIFO tests timed out at 3s, marker-only file was overwritten, missing fchmod caused failure. Atomic-link collision tests already passed. |
| EVD-M02-C04 | `.venv/bin/python -m pytest -q tests/test_cache_destinations.py tests/test_graph_cache.py tests/test_context_engine.py tests/test_graph_incremental.py` | `cache-green.log`: 62 passed/1 optional Roslyn skip, exit 0. Graph-v1 migration still works. |
| EVD-M02-C05 | `.venv/bin/python -m pytest -q -ra` | `cache-full-suite.log`: **755 passed/6 skipped in 31.26s**, exit 0. Five Roslyn and one trusted-binary-path skip. TypeScript dependency was installed from the existing pinned lock in M01, explaining 14 newly active baseline cases. |
| EVD-M02-C06 | Actual independent Codex agent `cache_review` inspected spec/source and ran 36 focused checks | Findings led to bounded safe readers, marker+envelope ownership, late-collision test, exact mode checks, portable fchmod fallback and final name recheck. No separate Codex Security scan claimed. |

Observable behavior: unknown existing contents are preserved; cache misses still compute from source and report persistence refusal. Recognizable damaged cache envelopes may be rebuilt, with data treated as untrusted. Project config names are excluded from cache reads/writes. Regular-file checks plus nonblocking/no-follow open prevent FIFO/symlink races from blocking these readers. All created/staged files are temporary test fixtures or explicitly selected cache destinations.

Concurrency boundary: creation cannot clobber a file appearing at publication. Refresh detects mutation through its last recheck but does not provide an OS compare-and-swap operation; the final check/replace window requires exclusive ownership of cache paths. Parent-directory mutation is not sandboxed. A Windows platform was not run; only absence of fchmod was simulated.

## Citation and diff path repair

Baseline `d388a27`; [contract](../../M02_CITATION_DIFF_CONTRACT.md). AUD-003/AUD-007, DS-012/DR-001, T01/T18. Logs are observations from the implementation worktree, not claims that every M02 requirement is complete.

| Evidence | Command / observation | Result |
|---|---|---|
| citation-red.log | Citation agent: regression tests before implementation | 20 failed, 44 passed, exit 1 |
| citation-green.log | `.venv/bin/pytest -q --tb=short tests/test_verification_queue.py tests/test_independent_challenge.py tests/test_human_resolution.py tests/test_challenge_transport.py tests/test_investigative_agents.py tests/test_operator_artifacts.py tests/test_real_repository_intake.py` | 103 passed, exit 0 |
| diff-path-red.log | `.venv/bin/python -m pytest -q tests/test_git_diff_paths.py` | 7 failed, 3 passed, exit 1 |
| diff-path-green.log | `.venv/bin/python -m pytest -q tests/test_git_diff_paths.py tests/test_review.py` | 20 passed, exit 0 before reviewer follow-ups |
| review-followup-red.log | `.venv/bin/python -m pytest -q tests/test_git_diff_paths.py tests/test_human_resolution.py` | 5 failed, 28 passed, exit 1; allocation bound, empty path, human citation IDs/path |
| review-followup-green.log | `.venv/bin/python -m pytest -q tests/test_git_diff_paths.py tests/test_review.py tests/test_verification_queue.py tests/test_independent_challenge.py tests/test_human_resolution.py tests/test_challenge_transport.py tests/test_investigative_agents.py tests/test_operator_artifacts.py tests/test_real_repository_intake.py` | 129 passed, exit 0 |
| citation-diff-full-suite.log | `.venv/bin/python -m pytest -q -ra` | **806 passed/6 skipped in 30.48s**, exit 0; five optional Roslyn checks and one interpreter trusted-binary-path check skipped |

## Static committed-review scope

Baseline `7e50c98`; [contract](../../M02_COMMITTED_SCOPE_CONTRACT.md). AUD-001 **partially repaired** for static CLI `review`; other investigation/AI/verification paths remain open. New source: git_review_scope.py; integrations: review.py and cli.py; tests: test_committed_review_scope.py. Parent implementation and source review only; delegated scope worker exhausted quota before edits. No independent scope review completion claimed.

| Evidence | Exact command | Observed result |
|---|---|---|
| scope-red.log | `.venv/bin/python -m pytest -q tests/test_committed_review_scope.py` | 5 failed/1 passed before implementation, exit 1; dirty/noncurrent source, absent provenance, ambient Git selector and missing exclusions |
| scope-adversarial-red.log | Same scope test command during repair | 2 failed/22 passed, exit 1; Windows reserved name and trailing-dot path accepted |
| scope-green.log | `.venv/bin/python -m pytest -q tests/test_committed_review_scope.py tests/test_review.py` | 42 passed in 3.35s, exit 0; includes corrupted-blob rejection and actual subprocess termination on stdout/stderr/time limits |
| scope-full-suite.log | `.venv/bin/python -m pytest -q -ra` | **838 passed/6 skipped in 36.36s**, exit 0; same five optional Roslyn and one trusted-binary-path skips |

## Committed scope hardening (format v2)

Base `24ef74f`. AUD-001 static committed `review` hardening after independent review. Round 1 workflow `wf_437dbd4b-f7e`: four lenses, 14 confirmed findings, two reproducing skeptics each. Round 2 workflow `wf_65ef559a-46d`: three lenses, 13 confirmed. Probes are in session scratch only, not retained in the repo. Contract revision: [M02_COMMITTED_SCOPE_CONTRACT](../../M02_COMMITTED_SCOPE_CONTRACT.md#hardening-revision-format-v2--2026-12-10). ADR-015.

| Evidence | Exact command | Observed result |
|---|---|---|
| scope-hardening-red.log | `.venv/bin/python -m pytest -q -p no:cacheprovider tests/test_committed_review_scope.py` on the round-1 tests before the fix | 14 failed/38 passed: attribute hiding (untracked/info/global and self-committed), non-UTF-8 abort, nonportable abort, collision abort, missing `review_id`/`excluded_changes` |
| scope-hardening-green.log | `.venv/bin/python -m pytest -q -p no:cacheprovider tests/test_committed_review_scope.py tests/test_review.py` | 79 passed, exit 0. The round-2 regressions (local config/driver/order/abbrev/xfuncname/precompose, grafts, file↔directory leaks, NFD, canonical/duplicate/file-directory collisions, NAME_MAX, completeness guard, shallow fail-closed) are included. Their red state was established by reviewer reproductions against the round-1 code, not by a separate retained log. |
| scope-hardening-full-suite.log | `.venv/bin/python -m pytest -q -p no:cacheprovider -ra` | **875 passed/6 skipped**, exit 0; same five Roslyn and one trusted-binary-path skips |
