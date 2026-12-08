---
name: daddy-suite
description: Coordinate engineering discovery, implementation, debugging, code review, application security, documentation, OpenAI development, GitHub and skill development using installed Daddy suite capabilities. Use for Daddy Reviews development and cross-tool engineering workflows.
---

# Daddy suite router
Read root AGENTS.md, .daddy/INDEX.md and .daddy/STATE.md. Use the canonical .daddy/MASTER_PLAN.md, relevant TASKS, CAPABILITY_MATRIX and acceptance gates; consult the previous review and suite docs for detailed R&D only. Identify user intent, scope, desired outcome and authority. Inspect actual available skills/tools, do not assume plugin availability.

Route to one workflow owner:
- Design/R&D/architecture/specifications: Daddy (if installed); use Superpowers brainstorming/planning only to fill gaps, avoid repeating approved design.
- Feature or bugfix: Superpowers plan/TDD or systematic debugging, isolated worktree where appropriate, independent spec and code reviews. Use Context7 for version-specific public docs; official docs fallback.
- General code review: Daddy Reviews, source-backed independent discovery and challenge. On Codex use available engine evidence and actual agents; never claim Claude-native Agent invocation. Preserve read-only scope.
- Security: Codex Security appropriate scan/triage/verify workflow if available; preserve threat model, scope and validation evidence. Separate explicit permission for private-code external scans, remediation, credential provisioning or publication.
- OpenAI app/agent/API: official OpenAI Developers skill matching task; API key operations require confirmation and no credential disclosure. Use docs before implementation.
- GitHub: installed GitHub tools or gh; inspect checks/logs for CI, address selected feedback, verify exact refs; no implicit push, merge, PR comment or approval.
- Skill/plugin development: available official creator tools, Superpowers writing-skills; inspect downloaded skills with Codex Security check-skills or manual static inspection before enabling. Do not execute untrusted hooks.
If missing capability, disclose it and use bounded fallback; no automatic installation or simulated tool success.
Verify scope, evidence, tests and incomplete coverage. Stop recursive review loops; report remaining defects and blockers. Do not confuse repository-local orchestration instructions with installed upstream plugins.
