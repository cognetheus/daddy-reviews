# M01 initial evidence

- [Corpus research](corpus-research.md): pinned ReviewBench manifests/goldens, root-license checks, a defined 25-case public smoke selection with two replacements, positive-label limitations, separate evaluator/reviewer input protocol, source-diff metadata discrepancy, and SWE-PRBench fallback. This is research, not completed materialization or a benchmark run. Original private corpus and competitor results remain absent.
- `npm ci --prefix tooling/typescript --ignore-scripts --no-audit --no-fund`: exit 0; [installation log](typescript-install.log). Uses the existing lock's TypeScript 6.0.3 integrity and license entry. No lifecycle scripts or new mandatory dependency.
- `.venv/bin/python -m pytest -q -ra tests/test_ts_semantic.py tests/test_context_engine.py`: exit 0; **31 passed/1 skipped in 4.61s**, [log](typescript-tests.log). Real optional TypeScript compiler adapter and context tests now execute; the skipped case needs Roslyn. This establishes reuse feasibility, not marginal defect-detection value or G2 completion.

Next: machine-readable public-case pin and safe immutable source intake, split reviewer inputs from evaluator labels, validate every label anchor against the exact diff. Native/plain/comparator runs must use matching source and disclosed budgets. Do not import future fixes or labels into reviewer workspaces.
