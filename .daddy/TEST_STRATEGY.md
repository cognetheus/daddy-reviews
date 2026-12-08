# Verification and competitive evaluation
## Baseline and corpus
Run existing project tests first using actual documented commands (pyproject defines pytest paths; resolve authorized environment before install). Record exact HEAD, dirty state, runtime/model/tool versions, OS/hardware, configs, permissions, latency and tokens. Preserve legacy baseline at pre-reset commit if accessible; no source modifications in review. Reproduce live empty result from authorized transcript/fixture if possible; otherwise report unreproduced cause, never fabricate.
Public smoke 25 ReviewBench tasks after verifying dataset license/availability. Private initial corpus: 20 historical bug-introducing PRs + 10 independently reviewed benign PRs across >=3 authorized projects; keep future fixes and gold labels inaccessible to reviewers, split by repo/time to limit leakage. Public held-out and CR-Bench/VeilPRBench independently reported if available/authorized. Seed fixture labels for untracked, clean tree, auth, retry, race, migrations, contracts and convention; no private source in git reports. Benign labels not exhaustive; adjudicate new valid findings.
## Test catalog (requirements trace in REQUIREMENTS)
| Test | Positive and negative evidence |
|---|---|
| T00 baseline | reproducible prior/native/plain model results and failure transcript/limitation; pinned source, commands, exit codes, coverage |
| T01 scope | staged+unstaged+untracked-only; clean repo audit; branch merge-base, dirty source separation, symlink/path escape, changed head, no edit |
| T02 review | native agent traces, defect and safe decoy, actionable cited finding, refuted and unresolved states, malformed result/timeout/injection, no silent empty |
| T03 capabilities | each installed provider manifest and supported operation; missing tool, auth refused, unsupported host, no duplicate routing or implicit actions |
| T04 context | explicit/scoped/inferred rules, conflicting rules, documented exception, existing reusable function, false duplication, missing docs |
| T05 adapters | SARIF/JSON normalization, invalid path, malformed output, timeout/missing tool, malicious config/plugin, duplicate diagnostics, unchanged source |
| T06 semantics | exact symbol/reference goldens; alias/reexport/overload/dynamic unknown, rename/delete/cycles, config/dependency changes, stale/corrupt index, cold/warm timing |
| T07 impact | direct/transitive exact paths, API/schema/event migration break, auth guards, retry, race, partial transaction, unchanged consumers, safe decoys |
| T08 challenge | independent parallel discovery and fresh challenger trace, counterexample, missed defect, contradictory findings, budget exhaustion, paired precision/recall |
| T09 architecture | actual invariant/boundary break, intentional exception, alternatives/decision tradeoffs, no invented conventions |
| T10 delivery | disposable worktree feature and bugfix, test-first red/green evidence, independent spec/code review, failed tests, no branch deletion without authority |
| T11 security | authorized threat model/scan/diff/triage/dependency/fix/verify/export, false positive, missing provider, stale evidence, no unauthorized external scan/patch/publish |
| T12 GitHub | PR base/head and deleted lines, CI log/error, issue/comment workflow, stale head, repeat/idempotency, permission denied, no auto-approval |
| T13 feedback | approved repository/rule fingerprint, expiry/revocation, malicious feedback, cross-repo isolation, regression of severe recall |
| T14 hosts | real Claude and Codex session traces, CLI/MCP schema and bounded query, missing adapter, malformed response, cancellation; document ChatGPT limits |
| T15 developer tools | version-specific docs and fallback, OpenAI SDK/API/app workflows where supported, credential refusal/redaction, skill inspection/creator workflow |
| T16 packaging | clean install per supported host, upgrade, version conflict, missing plugin, rollback, full registry reconciliation, license/integrity |
| T17 comparison | matched immutable PRs, fixed task scope/model budget where controllable, paired outcomes, blinded labels, repeats, held-out, competitor access status |
| T18 hardening | permission/egress, source injection, secret leakage, path traversal, timeout/cancel, resource caps, recovery/rollback, pilot and explicit release acceptance |
## Experiments
E01 legacy, E02 plain Claude, E03 native multi-agent, E04 analyzer-only, E05 native+analyzers, E06 native+semantic, E07 full without challenger, E08 full with challenger, E09 CodeRabbit, E10 Sourcery, E11 Greptile if accessible. E12 plain Codex and E13 upstream standalone vs integrated delivery workflow. Same pinned revisions and comparable budgets; disclose product defaults/unequal budgets. Repeat >=3 times on selected subset to assess stochastic variance. Human blinded adjudication by root cause and actionable impact; unmatched candidate unresolved until checked, not automatically FP. Report TP/FP/FN, precision=TP/(TP+FP), recall=TP/(TP+FN), F1, severe recall, duplicate/noise per PR, coverage, p50/p95 time, token/cost, acceptance and task success. Report undefined denominators, confidence/variance and raw counts. No tuning holdout. Measure quality delta at each M05-M14 gate, not only final release.
