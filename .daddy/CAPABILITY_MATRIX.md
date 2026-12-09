# Capability coverage and integration inventory
Current measured discovery: [M03 version-specific registry](evidence/m03/provider-inventory.json) and [runtime/install evidence](evidence/m03/README.md). Three requested Codex packages installed; Claude basic host call succeeded; most provider capabilities remain untested and no product-native review/scan is implied. The table below remains a requirements seed, not proof of installed/runtime coverage.
All upstream capabilities below are requirements or reference capabilities, not verified installed. M03 discovers complete version-specific manifests, records every callable skill/command/tool and assigns tested, unsupported, blocked, or deferred (with reason); do not silently omit new capabilities. Per-host limits: Codex primary development, Claude Code initial native review, ChatGPT only supported skills/connectors; no identical runtime promise.
| Provider | Capability inventory seed | Mode / phase |
|---|---|---|
| Daddy | principal engineer, discovery, architecture, specs/modeling, R&D, AI/ML, data/automation, DevOps, security, delivery, mentorship, execution assurance, context | existing upstream skills via supported host, M03/M04/M15 |
| Superpowers | brainstorming; writing-plans; executing-plans; subagent-driven-development; dispatching-parallel-agents; test-driven-development; systematic-debugging; requesting-code-review; receiving-code-review; verification-before-completion; using-git-worktrees; finishing-a-development-branch; writing-skills; diagnosing-superpowers; using-superpowers | full upstream plugin MIT, M03/M04 |
| Codex Security | threat-model; security-scan; security-diff-scan; deep-security-scan; triage-finding; resolve-dependency-alert; fix-finding; verify-fix; track-findings; check-skills; cloud findings where enabled; security policy; scanner import/export; scan history; ownership; multi-repo/bulk and CI | full upstream plugin, optional CLI/SDK bridge, M10; supported capability discovery, authorization per operation |
| OpenAI Developers | documentation; Agents SDK; API keys; troubleshooting; Responses API/migration where supported; ChatGPT Apps SDK; app submission; Platform connector on supported Codex host | full official upstream; proprietary manifest, no copying; M12 |
| Context7 | resolve library; version-aware docs; lookup skill/CLI where available | full upstream or MCP, no duplicate config; M12 |
| GitHub | refs, files, PR diff/review, issues, checks/actions, gh-fix-ci, gh-address-comments, repository state | official plugin/gh; M13 |
| Skill/plugin tooling | skill-creator; skill-installer; plugin-creator; skill security inspection; package validation and install/upgrade | official host tools; M12/M16 |
| Daddy Reviews | working/branch/repo/architecture/decision, seven native agents, independent review and challenge, semantic queries, rule engine, evidence aggregation, blast radius | own engine + host adapters; M09A/M05-M11/M15 |
| CodeRabbit/Sourcery | actionable diff feedback, review UX, suppression, repository conventions | benchmark reference, M01/M17 |
| Greptile/Qodo/Bugbot | cross-file retrieval, test intelligence, bug detection | benchmark/reference, M01/M17 |
| CodeQL | semantic queries, source/sink, taint and data flow | reference and authorized imports only, M06/M08 |
| DeepSource | taxonomy, language analyzers, suppression, remediation | reference/optional import, M06 |
| ESLint | AST visitor, scope, code paths, rules, suggestions | optional isolated adapter, M06 |
| Pylint/Astroid | inference, checkers, Python semantics | optional isolated adapter, M06/M07 |
| SonarQube | complexity, duplication, coverage, maintainability, new-code quality | reference/authorized imports, M05/M06 |
| Semgrep CE/ast-grep | structural matching and supported taint | optional adapters, M06/M08 |
| Tree-sitter/SCIP/LSP/compiler APIs/Joern | syntax, resolved refs, CPG and flow | spike and selective integration, M07/M08 |
| Language-specific tooling | Ruff, Pyright, Biome, Bandit, Staticcheck/golangci-lint, SpotBugs, PMD, Checkstyle, Roslyn, PHPStan, Psalm, PHP-Parser, Clippy, rust-analyzer, Dart analyzer, SQLGlot/SQLFluff, Checkov, Trivy, ArchUnit, dependency-cruiser, OpenRewrite | measured need, R07 |
## Operator install reference
Use [suite charter](../docs/DADDY_SUITE_INTEGRATION.md#install-and-inspect-operator-codex-local-session) as prior instructions; verify commands against installed version and official docs before use. M03 requires explicit permission before installing/authenticating. Codex /plugins for full official plugins; Context7 upstream marketplace or MCP not both; Claude-native plugin checkout, upstream Superpowers and OpenAI Developers only where supported; Codex Security CLI/SDK adapter only after approved spike. Do not transfer credentials or private source between hosts automatically.
## Registry required fields
provider, host, installed version/source/hash/license, upstream capability ID, availability, supported operation, required permission, egress/cost, fallback, test evidence, status, reason. Persist sanitized registry under local runtime state (not secrets or private source in git). Each available capability smoke-tested or blocked with evidence. Release requires no silent gaps.
