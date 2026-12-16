# review-runtime

[![ci](https://github.com/lumikk3/review-runtime/actions/workflows/ci.yml/badge.svg)](https://github.com/lumikk3/review-runtime/actions/workflows/ci.yml)

A traceable **agent runtime for code review**. It turns open-ended model exploration into an observable, recoverable, replayable loop: tool registry and permissions, a PLAN → ACT → OBSERVE state machine, context budgeting, structured error recovery, a multi-role blackboard, deterministic aggregation, and Trace / replay / audit on top of a unified diff.

This is a runtime, not a prompt wrapper. The review use case is the workload that exercises the mechanisms.

## Status (2026-12-17)

- Engineering is interview-ready: 165 tests, Python 3.11/3.12 CI, ruff + mypy + coverage gates, Docker sandbox, MCP/A2A, dashboard, replay and audit.
- Real-effect evidence is still being collected. The main numbers in the repository come from deterministic replay and prove the pipeline, not model quality. A single real-model pilot on one synthetic diff (n=1) is documented as a pilot only.
- `scripts/evaluate.py` provides a one-shot baseline, repeated runs, bootstrap 95% confidence intervals, paired comparisons, and explicit per-model pricing. Replace the placeholder table below with real numbers after running 30 injected-defect PRs and 30 real PRs.
- Security: one-time confirmation tokens for write tools, write disable switch for CI, optional MCP bearer token, log redaction, prompt-injection and role-forgery tests.

The result table is deliberately a template, not a finished evaluation.

| group | n | Recall | Precision | FP/PR | Cost/PR | p95 latency |
|---|---:|---:|---:|---:|---:|---:|
| one-shot baseline | — | — | — | — | — | — |
| A single-role | — | — | — | — | — | — |
| D multi-role + independent verifier | — | — | — | — | — | — |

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
- An ablation table (A/B/C/D/Dprime) measures whether budgeting, self-review, independent verification, and thought leakage actually help. If the data says no, the project reports no gain.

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