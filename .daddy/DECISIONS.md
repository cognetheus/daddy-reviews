# Decision ledger
2026-12-08. Confirmed user direction: consolidate main, one-stop suite, full useful capability coverage; review is primary product goal. Proposed technical choices below are reversible pending M00/M01 evidence.
| ADR | Decision / alternatives | Rationale and trigger |
|---|---|---|
| ADR-001 | main consolidated; no other repo edits | prior explicit instruction; separate daddy-gpt remains untouched unless separately authorized |
| ADR-002 | native Claude-first review, platform-independent Python core | independent agent proof before infra; Codex adapter after contracts |
| ADR-003 | upstream plugin orchestration vs cloning | preserve full supported capability and licensing; never copy proprietary implementation |
| ADR-004 | optional analyzer evidence vs mandatory gating | legacy empty review feedback; direct source investigation survives tool failure |
| ADR-005 | native compiler/SCIP/LSP + SQLite baseline vs graph DB | evaluate Joern/CPG when data-flow quality merits overhead; no Neo4j/vector server now |
| ADR-006 | authorized CodeQL result imports only | CLI licensing/private-host restrictions; separate Semgrep rules/engine and Sonar edition checks |
| ADR-007 | baseline and M09A before larger semantic work | supersedes chronological M05-M09 ordering from discussion; quality over feature count |
| ADR-008 | review read-only, separate authorized side effects | protect source and account; no implicit scan egress, credentials, deployment, merge or publishing |
| ADR-009 | full upstream capability registry per host, not identical feature parity | official OpenAI Developers connector availability varies; missing capability disclosed |
| ADR-010 | benchmark gates with blinded adjudication | 70% recall/80% precision internal targets not measured; compare identical corpus, report limitations |
| ADR-011 | TS/Python priority, then Go/Java/C# | validate demand and existing adapter reuse; PHP/Rust/Dart/SQL/IaC follow |
| ADR-012 | defer governance, attestation, custom hosting, dashboard, Kubernetes | retain old engine until verified replacement; revisit only on measured requirements |
| ADR-013 | plan canonical under .daddy | old documents preserved for detailed references; new schedule and state authoritative |
| ADR-014 | cache writes require recognizable envelope ownership; preserve unknown corruption and compute without persistence | AUD-002 reproduced source loss. Shared bounded readers and writer retain known v1 upgrades. New creation cannot clobber; refresh requires exclusive cache-path ownership because portable replace is not compare-and-swap. Tests/EVD-M02-C01–06 verify the bounded contract, not a hostile-filesystem sandbox. |
| ADR-015 | committed scope classifies text from verified blobs and ignores Git attributes; nonportable/colliding paths are excluded, escaping paths abort | Independent review reproduced attribute-driven silent finding loss (including self-hiding committed attributes) and whole-review aborts from one legacy-encoded file or `aux.py`. Coverage must degrade explicitly instead of silently or totally. Supersedes the abort-on-nonportable rule of the first scope slice. |
| ADR-016 | every review mode reviews an immutable snapshot; native agents read persisted read-only snapshots under the Git directory; secret-candidate paths (well-known credential names, SSH private keys including `_sk` variants, `.env*` but not templates, `.aws/credentials`, `*.tfvars`, and any blob with a PEM private-key header, on either side of a change) are disclosed but never materialized or placed in a patch | AUD-006 and the native half of AUD-001: the bridge abstained on dirty branches and dropped untracked files, and Read/Glob/Grep agents read live bytes. Snapshots under `.git/daddy-reviews/scopes` avoid subagent permission prompts outside the workspace without touching the worktree, index or refs. Credentials must never reach model context even when committed; the path is still disclosed so leaks can be reported. |
Review ADRs on failed gate, new license constraints, host incompatibility or material user direction. Append superseding decisions, never erase history.
