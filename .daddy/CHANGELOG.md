# Planning changelog
- M02.4: repaired cache destination ownership and bounded cache reads (AUD-002); independent review, 26 new regression tests, full suite 755 passed/6 skipped. Added ADR-014 and explicit concurrency boundary; other M02 contracts remain open.
- 2026-12-08: M00 baseline audit at e51cfd5: reusable engine inventory, twelve observed defect/coverage items, independent review probes; available-environment suite 715 passed/20 skipped. Saved reproducible evidence and explicit runtime/corpus gaps; G0 partial. Production engine unchanged.
- 2026-12-08: consolidated PR #2 and historical pilot PR #1 into main; incremental-edge-cache already integrated. No branch deletion.
- 2026-12-08: added suite integration charter, repo-local Daddy suite router and AGENTS.md (e68c801).
- 2026-12-08: consolidate review P0-P8 and suite S0-S7 into .daddy master plan, requirements, architecture, research, capability matrix, decisions, tasks, tests, acceptance and state. Reorder M09A before semantic infrastructure; keep old docs as references. No product runtime implementation or test results claimed.

## 2026-12-09 — M02 citation and diff contracts
AUD-003/AUD-007 repaired with source-manifest revalidation, explicit unresolved challenge coverage, Git quoting/space handling and bounded header parsing. 806 passed/6 skipped; 51 added regressions. See M02_CITATION_DIFF_CONTRACT.md and evidence/m02. User authorized Conventional Commit checkpoints and pushing through the Cognetheus SSH alias, without co-author trailers. AUD-001 remains open.

## 2026-12-09 — committed static review scope
Static CLI review now pairs its patch with pinned Git head blobs, explicit base/head/merge-base IDs, source hashes and excluded coverage. Dirty files and subsequent branch movement cannot change that selected review. 32 regressions cover object identity, scope exclusions, bounds, cleanup and unsafe paths. Parent local verification complete; independent scope review pending due worker quota. AUD-001 is only partially closed; AI/investigation/verification/native scopes still require work.

## 2026-12-10 — committed scope hardening (format v2)
Two independent adversarial review rounds confirmed 27 findings, the most serious being silent finding loss through Git attributes and local config. Capture now uses an isolated object-only Git repository, blob-to-blob diffs with a pinned algorithm, byte-level text classification, explicit excluded changes, and ADR-015 path exclusions. 875 passed/6 skipped. The AUD-001 consumer map was recorded and slices A–E planned.

## 2026-12-10 — M09A.2 scope engine (slice A)
Every review mode now reads an immutable snapshot: working (including untracked), staged, branch, commit and repo, persisted under the Git directory with verify, release and sweep commands, and wired through the bridge, native skill and agents. Four independent adversarial review rounds confirmed 48 defects; all were fixed with regression tests or recorded as accepted limitations. Capacity limits now narrow coverage by change priority with disclosure instead of aborting, and diff time is bounded. 1009 passed/7 skipped; 64/64 fix-reverting mutations caught. Native host proof (M09A.3) is next.
