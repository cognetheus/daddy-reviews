# Current engineering state
2026-12-09. Canonical repository: cognetheus/daddy-reviews, `main`. Revalidate live HEAD/status on resume.

## Current checkpoint
- 2026-12-10: committed-scope **hardening (format v2)** after two independent adversarial review rounds (27 confirmed findings with reproductions; workflows wf_437dbd4b-f7e, wf_65ef559a-46d). Capture now runs in an isolated object-only Git repository: blob-to-blob diffs with a pinned algorithm, text classification from verified bytes, explicit `excluded_changes`, and the nonportable/collision exclusion policy (ADR-015). **875 passed/6 skipped**, exit 0; 37 new or strengthened scope regressions. Round-3 review of the rewrite was pending at commit. The AUD-001 consumer map (ai-review, ai-investigate, verify, challenge, human-verify, context, bridge, native skill/agents) is recorded in TASKS under "AUD-001 consumer map".
- Static committed `review` now reads pinned Git blobs with base/head/merge-base provenance, bounded materialization and explicit exclusions; [contract](M02_COMMITTED_SCOPE_CONTRACT.md). **838 passed/6 skipped in 36.36s**, exit 0; 32 new scope regressions. Parent implementation/review; independent scope review is pending after delegated worker quota exhaustion. AUD-001 remains open for AI/investigation/verification and native scopes.
- Previous slice: M02.3 AUD-003 citation contracts and AUD-007 Git paths verified; [contract](M02_CITATION_DIFF_CONTRACT.md), [evidence](evidence/m02/README.md). **806 passed/6 skipped in 30.48s**, exit 0; 51 additional regressions. Independent diff review and parent citation review addressed allocation and malformed-artifact defects. AUD-001 committed/live-source mixing remains open. User explicitly authorized checkpoint commits and pushes without co-author trailers.
- Latest implementation slice: M02.4 AUD-002 cache ownership repair verified; [contract](M02_CACHE_CONTRACT.md), [EVD-M02-C01–06](evidence/m02/README.md). Both caches preserve unrelated files, use bounded regular-file reads and retain recognized-cache upgrades. **755 passed/6 skipped**; 26 new regressions. Refresh requires exclusive cache-path ownership during its final check/replace window. M02 as a whole remains in-progress.
- M01 initial optional TS spike installed the existing pinned 6.0.3 lock without lifecycle scripts: 31 passed/1 Roslyn skip. [Public corpus research](evidence/m01/corpus-research.md) pins 25 intended cases and provenance; materialization/label checks and comparisons remain pending.
- M03 [provider inventory and runtime evidence](evidence/m03/README.md): authorized Superpowers 6.3.0, Codex Security 0.1.33 and OpenAI Developers 1.2.3 packages installed at curated revision 981b02c0. Actual Claude 2.1.339 tool-free smoke succeeded using existing sign-in. Provider-native review/scan/connectors remain untested; current session tools were not refreshed.
- M00 baseline source: `e51cfd59fe98382733f91b4b278fdd7aea99ca10`, initially clean and synchronized with origin. Pre-native parent `bb2abe5336f0055d40f06896b8e1c43ebdefe665` has identical engine files. Previous reset/pilot merge facts remain in Git history and the M00 tree.
- [M00 audit](M00_AUDIT.md): inventory of 254 tracked paths, 65 Python modules/14,390 lines, 76 test files, seven native agent prompts; twelve prioritized observed defects/coverage gaps, reuse decisions and staged repair mapping. No production engine changes in this slice.
- EVD-M00-001–010: [commands and artifacts](evidence/m00/README.md). Full available-environment suite: **715 passed, 20 skipped in 25.59s**, exit 0. Initial sandbox run: 711 passed/20 skipped/4 loopback permission failures, preserved separately. Optional TS/Roslyn and one binary-path check skipped; no full CI matrix claim.
- User approved local dependencies; `.venv` has pinned pytest/cryptography and editable package. Later user authorized commands within project scope without repeated permission requests. SSH remains `github-cognetheus`, Conventional Commits, never co-author trailers; checkpoint push to the existing repository explicitly authorized on December 9.
- Actual independent Codex audit agents reviewed source and reran saved probes; native Claude execution and competitor quality remain unverified. Primary harness fixes: isolate ambient Git selectors; explicitly label working-tree provenance. Source/dataset hashes independently matched baseline Git objects.

## Implementation ledger
| Task / gate | Disposition |
|---|---|
| M00.1 inventory and architecture/failure audit | verified at baseline; EVD-M00-001/006–010 |
| M00.2 available-environment baseline | verified with explicit 20 skips; EVD-M00-002–005/008; complete toolchain matrix remains unrun |
| M00.3 original empty review reproduction | local failure mechanisms reproduced; original transcript/revision/runtime unavailable, historic cause unproven |
| M00.4 legacy/plain/native comparisons | legacy source/dataset pinned; native/plain/comparator runs not done |
| M00.5 split and blinded labels | not-started; public corpus provenance and authorized private cases needed |
| M01 / M03 | in-progress: initial TS reuse/corpus research, source-level provider inventory, three package installs and live Claude host smoke; full workflow/corpus/provider tests pending |
| M02 | in-progress; AUD-002 cache slice verified. AUD-003 citation mismatch and AUD-007 paths now repaired. Static CLI AUD-001 source binding repaired locally; independent review and remaining endpoints pending; remaining schema/threat contracts unverified |
| M09A | existing seven agents and routing implemented-unverified; real host scope/parallel/challenge proof pending |
| M04–M08, M09B, M10–M18 | existing legacy components mapped; not verified against new acceptance gates |
| G0 | partial: inventory/tests repeatable, missing historical failure disclosed; licensed dataset and native comparisons incomplete |
| G1–G5 | not-run; no replacement or release claim |

## Observed capabilities and remaining dependencies
Daddy 1.7.0 skills used. Superpowers Claude 7.0.2 and installed Codex 6.3.0 are distinct pins; TDD/review instructions used with actual host tools. Context7 registered/cached for Claude but no tool exposed in this session. Codex Security/OpenAI Developers packages installed; live tools/auth unverified. `gh` 2.100.0 read-only API probe succeeded; SSH alias remains separate. Codex CLI 0.174.0-alpha.17 available. Claude absent from PATH but editor-bundled 2.1.339 authenticated host smoke succeeded. Java 25.0.1 and TS6.0.3 adapters exercised; .NET helper still absent. Full per-capability runtime discovery remains incomplete.

Original failed review transcript, native host execution, licensed public benchmark pin, authorized private corpus, blinded independent labels and competitor outputs are outstanding. Continue independent work; never invent these inputs or promote synthetic scores.

## Next exact action
Run round-3 independent review of the object-only scope rewrite and fix any confirmed findings. Then implement slice A (M09A.2): a scope engine with working (incl. untracked), staged, branch and repo modes, persistent read-only verified materialization, `scope`/`scope-verify` CLI and bridge, and native skill/agent wiring so agents read immutable snapshots. After that: slice B (committed manifests in semantic_contracts), C (ai-review/ai-investigate committed binding) and D (verify/challenge/human-verify rematerialization). M09A native proof comes after A. Do not start a graph/index rewrite.
