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
