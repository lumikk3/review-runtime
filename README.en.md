# review-runtime

[![ci](https://github.com/lumikk3/review-runtime/actions/workflows/ci.yml/badge.svg)](https://github.com/lumikk3/review-runtime/actions/workflows/ci.yml)

A traceable **agent runtime for code review**. It turns open-ended model exploration into an observable, recoverable, replayable loop: tool registry and permissions, a PLAN → ACT → OBSERVE state machine, context budgeting, structured error recovery, a multi-role blackboard, deterministic aggregation, and Trace / replay / audit on top of a unified diff.

This is a runtime, not a prompt wrapper. The review use case is the workload that exercises the mechanisms.

## Status (2026-12-18)

- Engineering is interview-ready: 211 tests, Python 3.11/3.12 CI, ruff + mypy + coverage gates, Docker sandbox, MCP/A2A, dashboard, replay and audit.
- Real-effect evidence now includes a frozen 18-case real-PR set (10 positive + 8 negative), a single baseline + D run, and a single Dprecision ablation. Replay still only proves the pipeline, not model quality.
- `scripts/evaluate.py` provides a one-shot baseline, repeated runs, bootstrap 95% confidence intervals, paired comparisons, and explicit per-model pricing. The results below are single-repeat and are not stable between-group gains.
- A runnable LangGraph multi-role implementation now exists in `benchmarks/langgraph_multi_role.py`; its `pr-153` single-case pilot found the label with 41k tokens but emitted 7 false positives. See [case 09](docs/case-studies/09-langgraph-pilot.md). The full 18-case comparison has not been run.
- Security: one-time confirmation tokens for write tools, write disable switch for CI, optional MCP bearer token, log redaction, prompt-injection and role-forgery tests.

| group | n | Recall | Precision | FP/PR | Negative silence | Token/PR |
|---|---:|---:|---:|---:|---:|---:|
| one-shot baseline | 18 | 0.500 [0.200, 0.800] | 0.375 [0.125, 0.625] | 0.417 [0.194, 0.639] | 4/8 | 13,282 |
| D multi-role + independent verifier | 18 | 0.600 [0.300, 0.900] | 0.105 [0.034, 0.180] | 0.845 [0.708, 0.953] | 1/8 | 114,739 |
| Dprecision ablation | 17/18 | 0.778 [0.444, 1.000] | 0.333 [0.135, 0.571] | 0.510 [0.304, 0.721] | 4/8 | 132,955 |

Dprecision removes style output and adds a test auditor. Versus D, precision improves by +0.196 [0.049, 0.365] and FP rate by -0.326 [-0.525, -0.147], but recall's interval crosses zero, one case fails on the 300k budget, and token cost is 10x baseline. Baseline and D used prompt `2026-12-17-r1`; Dprecision used `2026-12-18-r1`, so a strict same-version rerun is still required. This run does not support an overall superiority claim. See [case 08](docs/case-studies/08-dprecision-ablation.md).

## Quickstart

```bash
python -m pip install -e ".[dev]"
python -m pytest -q
python -m review_runtime.cli review \
  --diff review_runtime/evals/fixtures/minimal.diff \
  --group A --data-dir ./.review_data
python -m review_runtime.dashboard serve --root .
```

Without `LLM_API_KEY` the runtime uses a replay client; with a key it uses any OpenAI-compatible endpoint. Configure with `LLM_MODEL`, `LLM_BASE_URL`, `LLM_MODEL_VERIFIER`, and `REVIEW_DATA_DIR`. Secrets stay in a gitignored local env file or CI secrets; only `.env.example` is committed.

## What is actually agentic

- The model chooses tools, decides whether to gather more evidence, writes findings, self-reviews in group C, and answers the verifier's three deterministic checks in group D.
- The role set and phase order are a controlled workflow, not unbounded autonomy. This is intentional: trace/replay, budgets, role isolation, and deterministic aggregation need a bounded state machine.
- An ablation table (A/B/C/D/Dprime) measures whether budgeting, self-review, independent verification, and thought leakage actually help; Dprecision isolates precision-oriented runtime filters and a test auditor. If the data says no, the project reports no gain.

## Evaluate

```bash
python scripts/evaluate.py \
  --dataset path/to/dataset.yaml \
  --groups A,B,C,D,Dprime \
  --baseline --repeats 3 --pricing review_runtime/evals/pricing.yaml
```

Outputs `reports/eval/evaluation.json` and `evaluation.md`: mean + bootstrap CI per group, paired deltas against the one-shot baseline, sample sizes, model, and pricing source. `cost_usd` is `null` unless the model has an explicit price entry; the runtime never borrows another model's price.

## Design highlights

- JSONL traces are the source of truth; SQLite only indexes content and events.
- Deterministic IDs, deduplication, and idempotency keys make replay reproducible.
- Active context budgeting and a hard token ceiling are separate; group A can disable active trimming but never the hard stop.
- Conflicting verdicts are preserved as `needs_human`, not auto-adjudicated.
- Replay fixtures validate mechanism correctness; only real labeled PRs support quality claims.

## Docs

- [Design and tradeoffs](docs/design.md)
- [Evaluation protocol](docs/eval.md)
- [Security and threat model](docs/security.md)
- [Roadmap](docs/roadmap.md)
- [Chinese README](README.md)

## License

MIT. See [LICENSE](LICENSE).