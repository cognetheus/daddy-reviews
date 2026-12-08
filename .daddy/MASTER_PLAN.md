# Daddy Suite — master implementation plan
Version 1.0 | 2026-12-08 | canonical implementation sequence
Scope: cognetheus/daddy-reviews on main only. Existing plans retained as detailed historical design/R&D sources: [review engine](../docs/REVIEW_ENGINE_EXECUTION_PLAN.md), [suite integration](../docs/DADDY_SUITE_INTEGRATION.md), [native reset](../docs/CLAUDE_NATIVE_REVIEW.md). This catalog supersedes their scheduling/status and any contradictory priority. No other repository changes authorized by this plan.
## Outcome
A one-stop personal engineering suite: Daddy as engineering coordinator; Daddy Reviews as platform-independent review/program intelligence engine; Claude Code initial review runtime; Codex primary implementation host and supported review adapter; upstream Superpowers, Codex Security, OpenAI Developers, Context7, GitHub and skill/plugin creation capabilities integrated without unnecessary cloning. Replace Sourcery and CodeRabbit only after measured review quality. Full upstream capability inventory is required, not just the subset listed here; host limitations and optional licensed capabilities must be explicit.
## Execution order (IDs stable, numeric order is NOT execution order)
M00 -> M01/M03 (bounded parallel spikes) -> M02 -> M09A (early native review proof) -> M04/M05/M06 -> M07 -> M08 -> M09B -> M10/M11/M12/M13/M14 (by dependencies) -> M15 -> M16 -> M17 -> M18. M17 evaluation is incremental from M00, not postponed to the end. M10 security adapter can spike once M02 contracts exist; M12 docs routing can begin after M03. Read TASKS for exact dependencies and gates.
## Phase table
| ID | Deliverable | Primary dependency | Original mapping |
|---|---|---|---|
| M00 | Inventory, failure reproduction, baselines | none | P0, S2 |
| M01 | Competitor/dependency R&D and spikes | M00 | P0,P2-P5,S4 |
| M02 | Shared contracts, architecture, threat model | M00,M01 initial | P1-P5,S1 |
| M03 | Capability discovery and approved installations | M00 | S0,S1 |
| M04 | Superpowers full delivery workflow | M03,M09A | S5 |
| M05 | Repository and convention intelligence | M02,M09A | P4 |
| M06 | Analyzer imports, rule engine | M02,M09A | P2 |
| M07 | Language semantic indexing, incremental cache | M05,M06 contracts | P3 |
| M08 | Behavioral graph and transitive impact | M07 | P5 |
| M09A | Native Claude independent review and challenge | M02,M03 runtime | P1,S2 |
| M09B | Hybrid orchestration, risk routing, adversarial refinement | M08,M09A | P6 |
| M10 | Codex Security integration and independent AppSec | M02,M03; final M09B | S3 |
| M11 | Architecture and decision reviews | M05,M08,M09B | P4,P5 |
| M12 | OpenAI Developers, Context7, skill tooling | M03 | S5 |
| M13 | GitHub, CI/CD, PR comments | M09B,M10 contract | P7,S5 |
| M14 | Scoped feedback and learning | M09B | P6 |
| M15 | CLI, MCP and native host adapters | M09B,M10,M11,M12,M13,M14 | P7,S6 |
| M16 | Unified packaging, compatibility and rollback | M04,M15 | S6 |
| M17 | Competitive/ablation/held-out evaluation | starts M00; final M16 | P0,P8,S7 |
| M18 | Hardening, pilot, release | M17 | P8,S7 |
## Checkpoint gates
G0 inventory and baseline repeatable; G1 native review useful and runtime observable; G2 each new analyzer/index/graph adds adjudicated value; G3 cross-tool workflows execute safely; G4 installation/rollback repeatable; G5 release beats or matches best authorized comparator and meets internal quality targets. See ACCEPTANCE_CRITERIA. If no gain, investigate and remove complexity; never proceed merely because code compiles.
## Codex execution protocol
Read INDEX, STATE, current task in TASKS, matching requirements/gates, then actual source. Capture git HEAD/status, tool versions, existing tests. Use small scoped changes; preserve existing API unless migration/rollback specified. Plan test-first, implement, run positive/negative checks, independent review, repair/retest. Log command/exit status, sanitized artifact pointer, snapshot and observed result in STATE. Update task dispositions only with evidence. Stop on externally blocked permission, missing runtime or required design decision; continue independent tasks when safe. No automatic push/merge, deployment, secrets, private-code egress, external paid services or destructive actions without explicit authority. No claim of completion on unrun checks. Use worktrees only with permission and isolate experimental dependencies. Do not load untrusted hooks/configs. Never change daddy-gpt in this phase.
## Scope constraints and graduation
Retain Python core and existing semantic adapters where useful; local SQLite/FTS baseline; no mandatory paid analyzer, graph/vector server, model hosting, SaaS dashboard, governance/attestation or Kubernetes. Claude/Codex configured model may send source to provider: not an offline claim. TypeScript/Python first; Go/Java/C# next, PHP/Rust/Dart/SQL/IaC by demand and quality gates. Additional Git providers/IDE integrations deferred until validated need. Native host parity is capability-by-capability, not a promise of identical features.
