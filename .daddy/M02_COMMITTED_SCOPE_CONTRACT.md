# M02 committed review source contract

Baseline 7e50c98. This slice repairs AUD-001 for the static CLI `review --base ... --head ...` entry point. Requirements DS-012/DR-001; T01/T18. It does not complete all review scopes, all AUD-001 endpoints or M02.

The command resolves base and head once, requires exactly one merge base, and generates the diff between that merge base and the pinned head. Source context is materialized from the pinned head's raw Git blobs in a temporary directory. Dirty files, index changes and untracked files cannot alter that committed review. Ref movement after resolution cannot change the objects selected. Every materialized blob is checked against its Git object ID and receives a SHA-256 digest in the report. A source snapshot ID, patch hash, base/head/merge-base IDs and explicit exclusions accompany the review.

No checkout, archive extraction, filter, textconv, reviewed program or repository hook runs. Git receives isolated GIT_* selectors, disabled global/system config, disabled replace objects/lazy fetch, denied protocol defaults, disabled external diff/textconv/pager, explicit diff prefixes and markers. Local object storage/config remains part of the trusted Git environment; this does not authenticate authorship or signatures. Git executables and the host filesystem are not sandboxed against a hostile same-user process.

Limits: 2000 tree entries, 1 MB per materialized file, 32 MB aggregate candidate source, 2 MB tree listing, 8 MB diff, 4 KB stderr, 30 seconds per Git operation and 60 seconds for capture. Both output pipes are read with bounded retained buffers; a reader kills Git when its ceiling is exceeded. Cancellation and errors clean up processes and temporary source. Symlinks, gitlinks, oversized files and binary/non-UTF-8 contents are excluded explicitly. Unsafe/nonportable paths, case/Unicode collisions, ambiguous merge bases and aggregate capacity failures abort. Temporary paths are not retained in source identity.

`provenance.coverage` describes materialization only. It does not imply that every materialized file or behavior was analyzed. Existing Python and lexical JS/TS analysis limits and advisory findings still apply. Deletion/rename diffs are captured, but no new deletion-specific defect detector is introduced.

The existing `review_patch(root, patch)` API and `--diff-file` remain caller-supplied patch plus live working-tree source and now declare that unauthenticated provenance explicitly. AI/investigation CLI paths, later verification, staged/unstaged/untracked scopes and native host integration remain follow-up work. Do not infer that this repair closes AUD-001 everywhere.

Evidence: tests/test_committed_review_scope.py uses actual disposable Git repositories for dirty source, noncurrent commits, moving refs, symlink/gitlink/binary/large-file exclusions, rename/deletion, filters, ambient Git selectors, CRLF hashes, path collisions and cleanup. Focused and full results are recorded under evidence/m02. Delegated worker quota was exhausted before implementation; parent implemented and reviewed this slice directly. No independent review of this scope implementation has completed, and no native Claude or dedicated AppSec scan is claimed.

Rollback: revert this scoped commit. No changes to index, working tree or repository refs are made by the product command. Test fixtures create only their own disposable commits/refs.

## Hardening revision (format v2) — 2026-12-10

Two independent review rounds, each with four or three lenses and two reproducing skeptics per finding, found the following.

Round 1, on 24ef74f, confirmed 14 findings:
- Untracked, user-level and `.git/info` attributes, and attributes committed in the reviewed change itself (`-diff`, `binary`), could turn text hunks into `Binary files differ`. Findings were silently dropped while the report still claimed complete, authenticated coverage.
- A NUL-free non-UTF-8 text file in the diff aborted the whole review with a raw `UnicodeDecodeError`.
- Seven contract claims had no regression guard.

Round 2, on the first repair, confirmed 13 findings. All of them came from running `git diff` inside the live repository:
- Repository `.git/config` (`diff.algorithm`, `interHunkContext`, `orderFile`, `renameLimit`, `core.abbrev`) and `.git/info/attributes` drivers changed hunks and findings.
- `.git/info/grafts` changed the merge base.
- `core.precomposeUnicode` broke NFD paths.
- Literal pathspecs prefix-matched directories on file↔directory transitions, leaking excluded symlink, oversize and nonportable hunks, or aborting the review.
- Collision keys missed canonical-equivalent names, duplicates, and file/directory pairs.
- Over-long path components crashed materialization.

Revised capture:
- **Object-only Git.** Revisions are resolved once in the target repository. Every later read runs by object ID in a temporary bare repository. That repository borrows the target object store through `objects/info/alternates` and has no config, attributes, grafts, replace refs, shallow file, hooks or worktree. `GIT_GRAFT_FILE` is also set to the null device. A shallow boundary makes merge-base fail closed.
- **Text classification from bytes.** `diff --raw -z --no-abbrev -l1000` lists changes. Both sides of each regular-file change are read as hash-verified blobs and classified as text only if they are UTF-8 with no NUL. Modified text pairs are diffed blob-to-blob by object ID with `--text --diff-algorithm=myers --indent-heuristic --inter-hunk-context=0 --unified=0`. Hunk-header function context is dropped. Additions and deletions get exact whole-file hunks synthesized from the verified bytes. File headers are generated with Git C quoting. No pathspec is used. The parsed patch must touch exactly the classified text changes.
- **Explicit exclusions.** Binary/non-UTF-8, symlink, gitlink, unsupported-mode, oversized and head-excluded changes go to `provenance.excluded_changes` (old/new path, status, reason). `coverage` is `partial` whenever any exclusion exists. Hunks never cite unmaterialized source.
- **Path policy (ADR-015).** The following are excluded as `nonportable_path` or `path_collision` instead of being fatal: Windows devices, reserved characters, trailing dot/space, components over 255 UTF-8 bytes, canonical-caseless collisions (NFD∘casefold∘NFD), duplicate entries, and file/directory name pairs. Escaping, absolute, `.git`-aliasing, control-character and non-UTF-8 paths still abort.
- **Identity.** `review_id` binds `snapshot_id`, base, merge base, patch hash and excluded changes. `snapshot_id` remains the head-source identity. `format` is `daddy-reviews-committed-scope-v2`. `git_version` is recorded because hunk shape can differ between Git versions. SHA-1 and SHA-256 repositories are supported.

Remaining limits:
- Local object storage is trusted.
- The diff algorithm is Git's, so identity is stable only for a fixed Git version.
- The 2000-file/32 MB capture ceiling still aborts large repositories; this is tracked for the scope materialization slice.

### Round 3 (wf_911e7175-200) and slice A follow-ups
Patch fidelity: 1,250 randomized fixtures plus 17 edge cases matched real `git diff` parsing, with no defects.

Isolation findings:
- The target's commit-graph cache leaked through alternates and could hide a change. A tampered cache is local state, so the temp repository now sets `core.commitGraph=false`.
- Alternates chains at Git's nesting limit failed closed. Chains are now flattened, so every store is one hop from the temp repository.

Both have regression tests that fail against `ca679d9`.

Limits are now 20,000 files, 200 MB of materialized source, an 8 MB tree listing and a 120 s capture. Materialization is batched (16 MB or 2000 blobs per read). Large repositories no longer abort. The path policy is shared with every M09A.2 scope mode. Secret candidates are excluded as `secret_candidate` (ADR-016). See [M09A scope contract](M09A_SCOPE_CONTRACT.md).
