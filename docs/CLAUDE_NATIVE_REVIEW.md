# Claude-native review reset

User feedback: live project reviews returned no useful findings. Primary outcome is replacement of Sourcery and CodeRabbit, not governance infrastructure.

## Research
- https://aimultiple.com/ai-code-review-tools — 309 PR comparison; CodeRabbit ranked first on about 51% of PRs.
- https://www.codereviewbenchmark.com/ — different methodology; Greptile leads reported F1 in retrieved snapshot. Adoption-based labels are not complete defect truth.
- https://docs.sourcery.ai/reviews/review-rules/ — path-scoped natural-language rules.
- https://github.com/anthropics/claude-plugins-official/tree/main/plugins/code-review — parallel independent discovery and separate assessment.
- https://github.com/anthropics/claude-plugins-official/tree/main/plugins/pr-review-toolkit — specialized test, error and quality analysis.

Decision: native Claude orchestration first; existing Python engine optional. No new graph database, model service or governance subsystem until review quality warrants it. Existing engine and main remain intact.

## Try
From a target project with Claude Code installed, load a local checkout of this branch using `claude --plugin-dir /absolute/path/to/daddy-reviews`. Invoke `/daddy-reviews:review working`, `/daddy-reviews:review branch origin/main` (only if correct base), `/daddy-reviews:review repo`, `/daddy-reviews:review architecture`, or `/daddy-reviews:review decision <topic>`. Verify agent invocation in the session. Claude processes repository context using its configured model; do not use sensitive repositories without authorization.

## Acceptance (proposed, not measured)
1. Compare native Claude alone, legacy Daddy Reviews, new plugin, Sourcery and CodeRabbit on identical pinned PRs, using available authorized competitor access.
2. Start with 20 historical bug-introducing PRs and 10 independently reviewed clean PRs across at least three actual projects; hide later fixes from reviewers. Include untracked files, clean checkout repository audit, cross-service contract break, migration, authorization, race, retry and convention cases.
3. Record defect-level recall, precision, severe misses, actionable fixes, coverage, latency and tokens. Reviewers blinded to tool identity adjudicate findings; unresolved labels remain unresolved.
4. Initial targets: >=70% known-defect recall, >=80% actionable precision, no silent incomplete runs, and no worse than best accessible competitor on same corpus. These are targets, not claims; expand held-out corpus before declaring replacement.
5. Verify native agents actually launch, challenger refutes planted false positives, and source remains unchanged. No automatic merge or publishing.
6. Next: real runtime smoke test, then implement measured context/graph improvements only where missed defects justify them.

Status: agent definitions and orchestration committed; Claude runtime and real-project evaluation not run.
