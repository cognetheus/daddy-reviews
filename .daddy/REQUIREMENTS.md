# Requirements and traceability
Priorities P0 essential, P1 required for full suite release subject to supported host/license, P2 deferred by explicit decision. Existing DR IDs preserved. All statuses in STATE/TASKS; not implemented by this catalog.
| ID | Requirement | Priority | Phase | Proof |
|---|---|---|---|---|
| DR-001 | staged/unstaged/untracked/branch/committed snapshot review | P0 | M09A | T01 |
| DR-002 | bounded whole repo review, including clean checkout | P0 | M09A | T01 |
| DR-003 | explicit/scoped/inferred conventions with exceptions | P0 | M05 | T04 |
| DR-004 | resolved symbols, types, definitions, callers/references | P0 | M07 | T06 |
| DR-005 | direct/transitive blast radius with unknowns | P0 | M08 | T07 |
| DR-006 | functional correctness, regression, performance, reliability | P0 | M09A/M09B | T02,T08 |
| DR-007 | independent challenger and missed-defect search | P0 | M09A/M09B | T02,T08 |
| DR-008 | architecture and decision challenges against requirements | P0 | M11 | T09 |
| DR-009 | actionable evidence, impact, fix and regression test | P0 | M09A | T02 |
| DR-010 | deterministic analyzer SARIF/JSON adapters | P0 | M06 | T05 |
| DR-011 | scoped extensible rules, severity, suppression | P1 | M05/M06 | T04,T05 |
| DR-012 | duplication, reusable code, complexity and code health | P1 | M05/M06 | T04,T05 |
| DR-013 | selected control/data flow and taint, interprocedural | P1 | M08 | T07 |
| DR-014 | API/event/schema/config/migration cross-service compatibility | P1 | M08 | T07 |
| DR-015 | approved repository-scoped feedback with revocation | P1 | M14 | T13 |
| DR-016 | incremental snapshot-safe index/invalidation | P1 | M07 | T06 |
| DR-017 | GitHub PR/CI integration and authorized publication | P1 | M13 | T12 |
| DR-018 | additional Git providers and IDEs | P2 | deferred | new acceptance before work |
| DS-001 | Daddy one-entry-point, full capability registry, graceful degradation | P0 | M03/M15 | T03,T14 |
| DS-002 | full supported Superpowers workflows without duplicate planning | P1 | M04 | T10 |
| DS-003 | full supported Codex Security workflows, evidence bridge and explicit permissions | P1 | M10 | T11 |
| DS-004 | full supported OpenAI Developers workflows, safe credentials | P1 | M12 | T15 |
| DS-005 | Context7 version-specific documentation, sanitized queries | P1 | M12 | T15 |
| DS-006 | GitHub issues, PRs, CI triage, review comment handling | P1 | M13 | T12 |
| DS-007 | official skill/plugin creation, installation and safety inspection | P1 | M12/M16 | T15,T16 |
| DS-008 | Claude Code and Codex adapters, CLI and MCP, documented ChatGPT limits | P0 | M15 | T14 |
| DS-009 | versioned installation, compatibility, upgrade/rollback | P1 | M16 | T16 |
| DS-010 | complete review/engineering suite comparative evaluation | P0 | M00/M17 | T00,T17 |
| DS-011 | preserve Daddy discovery, R&D, design, AI/ML, infrastructure, delivery and context workflows | P0 | M03/M04/M15 | T03,T10,T14 |
| DS-012 | snapshot provenance, read-only defaults, no secret leakage or unauthorized side effects | P0 | M02/M18 and all phases | T18 |
| DS-013 | persistent evidence and resumable work, no silent incomplete runs | P0 | M00/M02/M18 | T00,T18 |
| DS-014 | user acceptance, release quality and rollback | P0 | M18 | T18 |
