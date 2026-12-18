"""真实数据集评测入口：baseline、重复运行、置信区间与结果表。

与 `evals.runner` 的区别：
- runner 负责离线回放冒烟，证明链路可运行；
- 评估入口面向使用者提供的真实标注数据，报告均值 + bootstrap 95% CI，
  并把 one-shot baseline 与 A/B/C/D/Dprime（可显式加入 Dprecision）放在同一张表里。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import review_runtime.tools  # noqa: F401
from review_runtime.aggregation.report import write_report
from review_runtime.config import GROUP_CONFIGS, PROMPT_VERSION, Config
from review_runtime.evals.baseline import GROUP as BASELINE_GROUP
from review_runtime.evals.baseline import oneshot_run_id, run_oneshot
from review_runtime.evals.metrics import (
    attach_run_snapshot,
    compute_metrics,
    load_cases,
    resolve_diff,
)
from review_runtime.evals.pricing import Pricing, load_pricing
from review_runtime.evals.runner import DiskCachingClient, FixtureReplayClient
from review_runtime.evals.stats import bootstrap_mean, per_case_differences
from review_runtime.llm import LLMClient, create_client
from review_runtime.runtime.loop import _run_id, run_review
from review_runtime.runtime.trace import TraceWriter

REPLAY_FIXTURE = (
    Path(__file__).with_name("fixtures") / "sample_replays.json"
)
PAIRED_METRICS = ("recall", "precision", "false_positive_rate", "cost_usd")
SUMMARY_METRICS = (
    "completion_rate",
    "recall",
    "precision",
    "false_positive_rate",
    "negative_case_accuracy",
    "line_accuracy",
    "cost_usd",
    "latency_p95_ms",
    "cumulative_tokens",
    "hallucinated_findings",
    "stuck_or_overflow_events",
)
TABLE_METRICS = (
    "recall",
    "precision",
    "false_positive_rate",
    "cost_usd",
    "latency_p95_ms",
)


def _prepare(path: Path, resume: bool) -> None:
    if resume:
        path.mkdir(parents=True, exist_ok=True)
        return
    shutil.rmtree(path, ignore_errors=True)
    path.mkdir(parents=True, exist_ok=True)


def _trial_suffix(repeats: int, trial: int) -> str:
    return f"-t{trial}" if repeats > 1 else ""


def _group_runs(runs: list[dict], group: str) -> list[dict]:
    return [run for run in runs if run["group"] == group]


def _summaries(runs: list[dict], groups: list[str]) -> dict[str, dict]:
    result = {}
    for group in groups:
        selected = _group_runs(runs, group)
        if not selected:
            continue
        result[group] = {
            "n": len(selected),
            "cases": len({run["case_id"] for run in selected}),
            "metrics": {
                name: bootstrap_mean(
                    run["metrics"].get(name) for run in selected
                )
                for name in SUMMARY_METRICS
            },
        }
    return result


def _per_case_metric(runs: list[dict], group: str,
                     metric: str) -> dict[str, list[float | None]]:
    values: dict[str, list[float | None]] = {}
    for run in _group_runs(runs, group):
        values.setdefault(run["case_id"], []).append(
            run["metrics"].get(metric)
        )
    return values


def _paired(runs: list[dict], groups: list[str]) -> dict[str, dict]:
    result: dict[str, dict] = {}
    if not _group_runs(runs, BASELINE_GROUP):
        return result
    for group in groups:
        result[group] = {}
        for metric in PAIRED_METRICS:
            differences = per_case_differences(
                _per_case_metric(runs, group, metric),
                _per_case_metric(runs, BASELINE_GROUP, metric),
            )
            result[group][metric] = bootstrap_mean(differences)
    return result


def _format(value: dict | None, digits: int = 3) -> str:
    if value is None:
        return "n/a"
    return f"{value['mean']:.{digits}f} [{value['lower']:.{digits}f}, {value['upper']:.{digits}f}]"


def _format_cost(value: dict | None) -> str:
    if value is None:
        return "n/a"
    return f"${value['mean']:.4f} [{value['lower']:.4f}, {value['upper']:.4f}]"


def _result_table(summary: dict[str, dict]) -> str:
    lines = [
        "| group | n | completed | recall | precision | FP/PR | cost/PR | p95 latency |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for group, data in summary.items():
        metrics = data["metrics"]
        lines.append(
            f"| {group} | {data['n']} | "
            f"{_format(metrics['completion_rate'])} | "
            f"{_format(metrics['recall'])} | "
            f"{_format(metrics['precision'])} | "
            f"{_format(metrics['false_positive_rate'])} | "
            f"{_format_cost(metrics['cost_usd'])} | "
            f"{_format(metrics['latency_p95_ms'], 1)} ms |"
        )
    return "\n".join(lines)


def _write_result(result: dict, output: Path) -> tuple[Path, Path]:
    json_path = output / "evaluation.json"
    md_path = output / "evaluation.md"
    json_path.write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    rows = result["summary"]
    paired = result["paired_vs_baseline"]
    lines = [
        "# 评测结果",
        "",
        f"- 数据模式：`{result['evaluation_mode']}`",
        f"- 数据集：`{result['dataset']}`",
        f"- 模型：`{result['pricing']['model']}`",
        f"- 每组 / 每 case 重复次数：{result['repeats']}",
        f"- prompt 版本：`{result['prompt_version']}`",
        f"- 生成时间：{result['generated_at']}",
        f"- 说明：{result['warning']}",
        "",
        "## 主结果（均值 [bootstrap 95% CI]）",
        "",
        _result_table(rows),
        "",
        "## 相对 one-shot baseline 的配对差值",
        "",
    ]
    if paired:
        lines += [
            "| group | recall Δ | precision Δ | FP/PR Δ | cost/PR Δ |",
            "|---|---:|---:|---:|---:|",
        ]
        for group, metrics in paired.items():
            lines.append(
                f"| {group} | {_format(metrics['recall'])} | "
                f"{_format(metrics['precision'])} | "
                f"{_format(metrics['false_positive_rate'])} | "
                f"{_format_cost(metrics['cost_usd'])} |"
            )
    else:
        lines.append(
            "未包含 one-shot baseline（离线回放模式下不运行 baseline）。"
            if result["evaluation_mode"] == "deterministic_replay"
            else "未包含 one-shot baseline（本次未传 --baseline）。"
        )
    lines += [
        "",
        "## 解读边界",
        "",
        "- 置信区间来自 bootstrap，只描述当前样本与当前 prompt/模型的不确定性，",
        "  不是统计显著性检验；样本少时区间会很宽，应如实报告。",
        "- `deterministic_replay` 仅证明评测链路可运行，不能当作模型效果结论。",
        "- `cost_usd` 只在 `pricing.yaml` 中显式配置该模型单价时可用。",
    ]
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return json_path, md_path


def evaluate(
    dataset: str | None,
    groups: tuple[str, ...],
    *,
    out: str | Path = "reports/eval",
    trace_dir: str | Path = "traces/eval",
    repeats: int = 1,
    baseline: bool = False,
    pricing_path: str | Path | None = None,
    resume: bool = False,
    limit: int | None = None,
    seed: int = 7,
) -> dict:
    cases, dataset_path, is_sample = load_cases(dataset)
    if limit is not None:
        cases = cases[:limit]
    if not is_sample and not os.getenv("LLM_API_KEY", "").strip():
        raise ValueError("真实数据集评测需要设置 LLM_API_KEY")
    if repeats < 1:
        raise ValueError("repeats 必须 >= 1")

    pricing: Pricing = load_pricing(pricing_path)
    output = Path(out)
    traces = Path(trace_dir)
    _prepare(output, resume)
    _prepare(traces, resume)
    replays = (
        json.loads(REPLAY_FIXTURE.read_text(encoding="utf-8"))
        if is_sample else {}
    )
    runs: list[dict] = []

    def record(case: dict, diff: str, group: str, trial: int,
               run_id: str) -> dict:
        data_dir = output / ".data" / run_id
        _prepare(data_dir, resume)
        trace_path = traces / f"{run_id}.jsonl"
        if not resume:
            trace_path.unlink(missing_ok=True)
        trace = TraceWriter(data_dir=data_dir, trace_dir=traces)
        if is_sample:
            base_client: LLMClient = FixtureReplayClient(
                replays["cases"][case["case_id"]], group, diff, run_id
            )
        else:
            base_client = create_client(
                run_id, data_dir=data_dir, trace_dir=traces
            )
        client = DiskCachingClient(base_client, data_dir / "llm_cache")
        if group == BASELINE_GROUP:
            report = asyncio.run(
                run_oneshot(diff, client, trace, run_id=run_id)
            )
        else:
            group_config = GROUP_CONFIGS[group]
            report = asyncio.run(
                run_review(
                    diff,
                    Config(
                        group=group,
                        precision_mode=(
                            bool(group_config.get("precision_mode"))
                            and not is_sample
                        ),
                        test_auditor=(
                            bool(group_config.get("test_auditor"))
                            and not is_sample
                        ),
                    ),
                    client,
                    trace,
                    run_id=run_id,
                )
            )
        write_report(report, output / "reports")
        events = trace.events(run_id)
        state, board = trace.resume(run_id)
        attach_run_snapshot(
            events, state, board, report.findings, report.verdicts
        )
        metrics = compute_metrics(
            events,
            case["labels"],
            bool(case.get("is_negative", len(case["labels"]) == 0)),
            pricing=pricing,
        )
        return {
            "case_id": case["case_id"],
            "group": group,
            "trial": trial,
            "run_id": run_id,
            "trace": str(trace_path),
            "is_negative": bool(
                case.get("is_negative", len(case["labels"]) == 0)
            ),
            "metrics": metrics,
        }

    baseline_skipped = False
    for case in cases:
        diff = resolve_diff(
            case["diff_path"], dataset_path
        ).read_text(encoding="utf-8")
        for trial in range(1, repeats + 1):
            suffix = _trial_suffix(repeats, trial)
            if baseline and not is_sample:
                run_id = oneshot_run_id(diff, suffix)
                runs.append(record(case, diff, BASELINE_GROUP, trial, run_id))
            elif baseline:
                baseline_skipped = True
            for group in groups:
                run_id = _run_id(diff, group) + suffix
                runs.append(record(case, diff, group, trial, run_id))

    all_groups = ([BASELINE_GROUP] if not baseline_skipped else []) + list(groups)
    summary = _summaries(runs, all_groups)
    paired = _paired(runs, list(groups))
    result: dict[str, Any] = {
        "warning": (
            "样例数据，非真实评测结果" if is_sample
            else "使用者提供的真实标注数据集；请同时报告样本量与失败分析"
        ),
        "evaluation_mode": (
            "deterministic_replay" if is_sample else "live_labeled"
        ),
        "is_real_model": not is_sample,
        "dataset": str(dataset_path),
        "repeats": repeats,
        "seed": seed,
        "prompt_version": PROMPT_VERSION,
        "generated_at": datetime.now(UTC).isoformat(
            timespec="seconds"
        ),
        "pricing": {
            "model": pricing.model,
            "input_usd_per_million": pricing.input_usd_per_million,
            "output_usd_per_million": pricing.output_usd_per_million,
            "known": pricing.known,
            "source": pricing.source,
        },
        "baseline_skipped": baseline_skipped,
        "group_configs": GROUP_CONFIGS,
        "runs": runs,
        "summary": summary,
        "paired_vs_baseline": paired,
    }
    json_path, md_path = _write_result(result, output)
    result["outputs"] = {"json": str(json_path), "markdown": str(md_path)}
    return result


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="真实数据集评测：one-shot baseline + A/B/C/D/Dprime（Dprecision 需显式加入）"
    )
    parser.add_argument("--dataset", help="真实标注数据集 YAML；省略时使用内置样例")
    parser.add_argument("--groups", default="A,B,C,D,Dprime")
    parser.add_argument("--out", default="reports/eval")
    parser.add_argument("--trace-dir", default="traces/eval")
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument(
        "--baseline", action="store_true", help="加入 one-shot baseline"
    )
    parser.add_argument("--pricing", help="价格配置 YAML")
    parser.add_argument("--limit", type=int, help="只跑前 N 个 case（调试用）")
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument(
        "--resume", action="store_true",
        help="复用已有 trace 与 LLM 缓存；默认每次清理",
    )
    return parser


def main() -> None:
    args = _parser().parse_args()
    groups = tuple(item.strip() for item in args.groups.split(",") if item.strip())
    unknown = set(groups) - set(GROUP_CONFIGS)
    if not groups or unknown or len(set(groups)) != len(groups):
        raise SystemExit(f"groups 必须是不重复的实验组名称，收到：{args.groups}")
    result = evaluate(
        args.dataset,
        groups,
        out=args.out,
        trace_dir=args.trace_dir,
        repeats=args.repeats,
        baseline=args.baseline,
        pricing_path=args.pricing,
        resume=args.resume,
        limit=args.limit,
        seed=args.seed,
    )
    print(json.dumps({
        "outputs": result["outputs"],
        "summary": result["summary"],
        "warning": result["warning"],
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()