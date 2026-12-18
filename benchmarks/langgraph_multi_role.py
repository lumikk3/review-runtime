"""LangGraph 多角色近似实现，用于同数据集横向对比。

它不是本运行时的等价替代：没有工具、上下文预算、独立 Verifier 和写操作门禁，
只是用 LangGraph 的图编排复用同一组角色 prompt 与确定性去重。因此结果只能回答
“框架编排本身能带来多少增益”，不能回答“框架能否替代运行时”。
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import re
import time
from operator import add
from pathlib import Path
from typing import Annotated, Any, TypedDict

from review_runtime.aggregation.report import resolve_conflicts
from review_runtime.config import PROMPT_VERSION
from review_runtime.evals.metrics import load_cases, resolve_diff, score_findings
from review_runtime.evals.stats import bootstrap_mean, per_case_differences
from review_runtime.llm import OpenAICompatibleClient
from review_runtime.models import Finding, Message
from review_runtime.runtime.context import count_tokens

ROLES = ("bug_hunter", "security_auditor", "style_perf_auditor")
CATEGORIES = {"bug", "security", "performance", "style"}
SEVERITIES = {"blocker", "major", "minor", "nit"}
_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)
_OUTPUT_CONTRACT = """\
上面的工具步骤不适用于本次运行：你没有工具，不能读取仓库，也不能请求澄清。
只根据下面的 unified diff 取证，输出一个 JSON 对象：
{"findings":[{"file":"...","line_start":1,"line_end":1,
"category":"bug|security|performance|style",
"severity":"blocker|major|minor|nit",
"evidence":"...","trigger":"...","suggestion":"...","confidence":0.6}]}。
行号必须是 diff 新文件行号；没有问题时 findings 为空数组。
最多输出 5 条 finding；每条 evidence、trigger、suggestion 各不超过 80 字，
不要长篇分析或逐步推理。不要输出 markdown 代码块或解释文字。"""


class ReviewState(TypedDict):
    diff: str
    raw_findings: Annotated[list[dict], add]
    usage: Annotated[list[dict], add]
    errors: Annotated[list[str], add]
    findings: list[dict]
    raw_count: int
    merged_count: int


def _role_prompt(role: str) -> str:
    root = Path(__file__).resolve().parents[1] / "review_runtime" / "roles"
    text = (root / f"{role}.md").read_text(encoding="utf-8").strip()
    return f"{text}\n\n{_OUTPUT_CONTRACT}"


def _extract_json(content: str) -> dict[str, Any]:
    text = _FENCE.sub("", (content or "").strip()).strip()
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end <= start:
        raise ValueError("模型输出里没有 JSON 对象")
    payload = json.loads(text[start:end + 1])
    if not isinstance(payload, dict) or not isinstance(payload.get("findings"), list):
        raise ValueError("模型输出不符合 findings 契约")
    return payload


def _as_int(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if isinstance(value, float) and not value.is_integer():
        return None
    return int(value)


def normalize_findings(raw: list[Any], role: str) -> tuple[list[dict], int]:
    findings: list[dict] = []
    dropped = 0
    for item in raw:
        if not isinstance(item, dict):
            dropped += 1
            continue
        file = str(item.get("file", "")).strip()
        start = _as_int(item.get("line_start"))
        end = _as_int(item.get("line_end"))
        category = str(item.get("category", "")).lower()
        severity = str(item.get("severity", "")).lower()
        if (
            not file or start is None or end is None or start < 1 or end < start
            or category not in CATEGORIES or severity not in SEVERITIES
        ):
            dropped += 1
            continue
        confidence = item.get("confidence", 0.6)
        try:
            confidence = min(1.0, max(0.0, float(confidence)))
        except (TypeError, ValueError):
            confidence = 0.6
        finding_id = hashlib.sha256(
            f"{role}|{file}|{start}|{end}|{category}".encode()
        ).hexdigest()[:16]
        findings.append({
            "id": finding_id,
            "file": file,
            "line_start": start,
            "line_end": end,
            "category": category,
            "severity": severity,
            "evidence": str(item.get("evidence", "")),
            "trigger": str(item.get("trigger", "")),
            "suggestion": str(item.get("suggestion", "")),
            "confidence": confidence,
            "author_role": role,
            "step": 1,
        })
    return findings, dropped


def build_graph(client: OpenAICompatibleClient, concurrency: int = 1):
    from langgraph.graph import END, START, StateGraph

    semaphore = asyncio.Semaphore(max(1, concurrency))

    async def run_role(role: str, state: ReviewState) -> dict[str, Any]:
        prompt = _role_prompt(role)
        messages = [
            Message("system", prompt, count_tokens(prompt), "instruction", pinned=True),
            Message(
                "user", f"评审以下 unified diff：\n{state['diff']}",
                count_tokens(state["diff"]), "goal", pinned=True,
            ),
        ]
        started = time.perf_counter()
        print(f"[{role}] start", flush=True)
        try:
            async with semaphore:
                response = await client.generate(messages, [])
            payload = _extract_json(response.content or "")
            findings, dropped = normalize_findings(payload["findings"], role)
            errors = [f"{role}: dropped {dropped} invalid finding"] if dropped else []
            print(
                f"[{role}] done {response.input_tokens}in/{response.output_tokens}out "
                f"findings={len(findings)} dropped={dropped} "
                f"{(time.perf_counter() - started):.1f}s",
                flush=True,
            )
            return {
                "raw_findings": findings,
                "errors": errors,
                "usage": [{
                    "role": role,
                    "input_tokens": response.input_tokens,
                    "output_tokens": response.output_tokens,
                    "latency_ms": (time.perf_counter() - started) * 1000,
                }],
            }
        except Exception as exc:
            print(
                f"[{role}] failed {type(exc).__name__}: {str(exc)[:200]} "
                f"{(time.perf_counter() - started):.1f}s",
                flush=True,
            )
            return {
                "errors": [f"{role}: {type(exc).__name__}: {exc}"[:500]],
                "usage": [{
                    "role": role,
                    "input_tokens": 0,
                    "output_tokens": 0,
                    "latency_ms": (time.perf_counter() - started) * 1000,
                }],
            }

    def merge(state: ReviewState) -> dict[str, Any]:
        findings: list[Finding] = []
        for raw in state["raw_findings"]:
            try:
                findings.append(Finding.model_validate(raw))
            except ValueError:
                continue
        resolved, _ = resolve_conflicts(findings, [])
        return {
            "findings": [finding.model_dump(mode="json") for finding in resolved],
            "raw_count": len(state["raw_findings"]),
            "merged_count": len(resolved),
        }

    def make_node(role: str):
        async def node(state: ReviewState) -> dict[str, Any]:
            return await run_role(role, state)
        return node

    graph = StateGraph(ReviewState)
    graph.add_node("merge", merge)
    for role in ROLES:
        graph.add_node(role, make_node(role))
        graph.add_edge(START, role)
        graph.add_edge(role, "merge")
    graph.add_edge("merge", END)
    return graph.compile()


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _report_metrics(findings: list[dict], case: dict) -> dict[str, Any]:
    return score_findings(findings, case["labels"], bool(case["is_negative"]))


def _summary(metrics: list[dict[str, Any]]) -> dict[str, Any]:
    keys = (
        "completion_rate", "recall", "precision", "false_positive_rate",
        "negative_case_accuracy", "line_accuracy", "cumulative_tokens",
        "wall_ms", "finding_count",
    )
    return {
        key: bootstrap_mean(item.get(key) for item in metrics)
        for key in keys
    }


def _reference_metrics(
    reference: dict[str, Any] | None, group: str,
) -> dict[str, dict[str, list[float | None]]]:
    metrics: dict[str, dict[str, list[float | None]]] = {}
    if not reference:
        return metrics
    for run in reference.get("runs", []):
        if run.get("group") != group:
            continue
        case_id = run["case_id"]
        metrics.setdefault(case_id, {})
        for key, value in (run.get("metrics") or {}).items():
            metrics[case_id].setdefault(key, []).append(value)
    return metrics


def _paired(
    ours: dict[str, dict[str, list[float | None]]],
    reference: dict[str, dict[str, list[float | None]]],
    key: str,
) -> dict | None:
    left = {case: values.get(key, []) for case, values in ours.items()}
    right = {case: values.get(key, []) for case, values in reference.items()}
    return bootstrap_mean(per_case_differences(left, right))


def _fmt(value: dict | None, digits: int = 3) -> str:
    if value is None:
        return "n/a"
    return f"{value['mean']:.{digits}f} [{value['lower']:.{digits}f}, {value['upper']:.{digits}f}]"


def _markdown(result: dict[str, Any]) -> str:
    lines = [
        "# LangGraph 多角色近似对比",
        "",
        f"- 数据集：`{result['dataset']}`（sha256 `{result['dataset_sha256'][:12]}...`）",
        f"- 模型：`{result['model']}`，prompt 角色文件版本 `{result['prompt_version']}`",
        f"- 规模：{result['cases']} case，{result['repeats']} 次重复",
        "- 实现：LangGraph 三路并行角色 + 复用本项目确定性去重；无工具、无预算、无 Verifier",
        "",
    ]
    if result["cases"] < 18:
        lines.extend([
            f"> 注意：本轮只跑了 {result['cases']} 个 case，参考组是 full formal-v2 的 18 case；"
            "这是 pilot，不能直接把均值当作组间结论。",
            "",
        ])
    lines.extend([
        "| group | n | completed | recall | precision | FP rate | negative | line | token/case | wall/case |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ])
    summaries = dict(result.get("reference_summaries") or {})
    summaries["LangGraph multi-role"] = result["metrics"]
    labels = {
        "oneshot": "one-shot baseline",
        "D": "D multi-role + Verifier",
        "LangGraph multi-role": "LangGraph multi-role",
    }
    for group, summary in summaries.items():
        metrics = summary.get("metrics", summary)
        completed = metrics.get("completion_rate")
        completed_text = (
            f"{completed['mean'] * summary.get('cases', result['cases']):.0f}/"
            f"{summary.get('cases', result['cases'])}"
            if completed else "n/a"
        )
        token = metrics.get("cumulative_tokens")
        wall = metrics.get("wall_ms")
        token_text = f"{token['mean']:,.0f}" if token else "n/a"
        wall_text = f"{wall['mean'] / 1000:,.1f}s" if wall else "n/a"
        lines.append(
            f"| {labels.get(group, group)} | {summary.get('n', result['cases'])} | "
            f"{completed_text} | {_fmt(metrics.get('recall'))} | "
            f"{_fmt(metrics.get('precision'))} | "
            f"{_fmt(metrics.get('false_positive_rate'))} | "
            f"{_fmt(metrics.get('negative_case_accuracy'))} | "
            f"{_fmt(metrics.get('line_accuracy'))} | "
            f"{token_text} | {wall_text} |"
        )
    lines.extend([
        "",
        "配对差值（LangGraph - baseline）：",
        "",
    ])
    for key, value in (result.get("paired_vs_baseline") or {}).items():
        lines.append(f"- {key}：{_fmt(value)}")
    lines.extend(["", "配对差值（LangGraph - D）：", ""])
    for key, value in (result.get("paired_vs_D") or {}).items():
        lines.append(f"- {key}：{_fmt(value)}")
    lines.extend([
        "",
        "限制：这是“框架开箱/近似”对比，不是等价对比；LangGraph 实现没有工具、"
        f"上下文预算、独立 Verifier 和写操作门禁。本轮 n={result['cases']}，"
        "置信区间不是显著性检验。",
        "",
    ])
    return "\n".join(lines)


async def run(
    dataset: str,
    out: str | Path,
    *,
    repeats: int = 1,
    limit: int | None = None,
    concurrency: int = 1,
    reference_path: str | Path | None = None,
) -> dict[str, Any]:
    cases, dataset_path, _ = load_cases(dataset)
    if limit is not None:
        cases = cases[:limit]
    if repeats < 1:
        raise ValueError("repeats 必须 >= 1")
    if not os.getenv("LLM_API_KEY", "").strip():
        raise ValueError("真实对比需要设置 LLM_API_KEY")
    output = Path(out)
    reports_dir = output / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)
    model = os.getenv("LLM_MODEL", "gpt-4o-mini")
    graph = build_graph(OpenAICompatibleClient(), concurrency=concurrency)
    runs: list[dict[str, Any]] = []
    for case in cases:
        diff = resolve_diff(case["diff_path"], dataset_path).read_text(encoding="utf-8")
        for trial in range(1, repeats + 1):
            started = time.perf_counter()
            state = await graph.ainvoke({
                "diff": diff,
                "raw_findings": [],
                "usage": [],
                "errors": [],
                "findings": [],
                "raw_count": 0,
                "merged_count": 0,
            })
            wall_ms = (time.perf_counter() - started) * 1000
            errors = list(state.get("errors") or [])
            findings = list(state.get("findings") or [])
            usage = list(state.get("usage") or [])
            metrics = {
                key: None for key in (
                    "recall", "precision", "false_positive_rate",
                    "negative_case_accuracy", "line_accuracy",
                )
            }
            if not errors:
                metrics.update(_report_metrics(findings, case))
            metrics["completion_rate"] = 1.0 if not errors else 0.0
            metrics["cumulative_tokens"] = float(sum(
                item.get("input_tokens", 0) + item.get("output_tokens", 0)
                for item in usage
            ))
            metrics["wall_ms"] = wall_ms
            metrics["finding_count"] = float(len(findings))
            run_id = (
                f"langgraph-{hashlib.sha256(diff.encode('utf-8')).hexdigest()[:16]}"
                + (f"-t{trial}" if repeats > 1 else "")
            )
            report = {
                "run_id": run_id,
                "group": "LangGraph",
                "findings": findings,
                "verdicts": [],
                "conflicts": [],
                "stop_reason": "completed" if not errors else "parse_error",
                "metrics": metrics,
                "metadata": {
                    "schema_version": 1,
                    "group": "LangGraph",
                    "diff_sha256": hashlib.sha256(diff.encode("utf-8")).hexdigest(),
                    "prompt_version": PROMPT_VERSION,
                    "model": model,
                    "evaluation_mode": "live_labeled",
                    "roles": list(ROLES),
                },
            }
            (reports_dir / f"{run_id}.json").write_text(
                json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            runs.append({
                "case_id": case["case_id"],
                "trial": trial,
                "run_id": run_id,
                "report": str(reports_dir / f"{run_id}.json"),
                "errors": errors,
                "usage": usage,
                "raw_count": state.get("raw_count", 0),
                "merged_count": state.get("merged_count", 0),
                "metrics": metrics,
            })
            print(
                f"{case['case_id']} trial={trial} "
                f"{report['stop_reason']} findings={len(findings)} "
                f"errors={len(errors)} wall={wall_ms / 1000:.1f}s"
            )

    metrics = [run["metrics"] for run in runs]
    reference = None
    reference_summaries = {}
    if reference_path:
        path = Path(reference_path)
        if path.exists():
            reference = json.loads(path.read_text(encoding="utf-8"))
            reference_summaries = reference.get("summary") or {}
    ours = {
        run["case_id"]: {
            key: [run["metrics"].get(key)]
            for key in (
                "recall", "precision", "false_positive_rate",
                "negative_case_accuracy", "line_accuracy", "cumulative_tokens",
            )
        }
        for run in runs
    }
    paired_baseline = {}
    paired_d = {}
    for key in ("recall", "precision", "false_positive_rate",
                "negative_case_accuracy", "line_accuracy", "cumulative_tokens"):
        baseline = _reference_metrics(reference, "oneshot")
        d_group = _reference_metrics(reference, "D")
        if baseline:
            paired_baseline[key] = _paired(ours, baseline, key)
        if d_group:
            paired_d[key] = _paired(ours, d_group, key)
    result = {
        "artifact": "langgraph-multi-role-comparison",
        "evaluation_mode": "live_labeled",
        "dataset": str(dataset_path),
        "dataset_sha256": _sha256(dataset_path),
        "model": model,
        "prompt_version": PROMPT_VERSION,
        "roles": list(ROLES),
        "repeats": repeats,
        "cases": len({run["case_id"] for run in runs}),
        "runs": len(runs),
        "metrics": _summary(metrics),
        "reference_summaries": reference_summaries,
        "paired_vs_baseline": paired_baseline,
        "paired_vs_D": paired_d,
        "findings": sum(run["metrics"]["finding_count"] for run in runs),
        "raw_findings": sum(run["raw_count"] for run in runs),
        "merged_findings": sum(run["merged_count"] for run in runs),
        "errors": sum(len(run["errors"]) for run in runs),
        "runs_detail": runs,
        "caveats": [
            "Framework-native approximation: no tools, context budget, independent verifier, or write gating.",
            f"Single repeat, n={len({run['case_id'] for run in runs})}; bootstrap CIs describe this sample, not statistical significance.",
            "The LangGraph graph reuses this project's role prompts and deterministic dedupe; it is not an independent reimplementation.",
            "Model and prompt are the same as formal-v2, but the LangGraph prompt adds a no-tools output contract.",
        ],
    }
    (output / "results.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (output / "results.md").write_text(_markdown(result), encoding="utf-8")
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="LangGraph 多角色横向对比")
    parser.add_argument("--dataset", default="reports/datasets/formal-v2/dataset.yaml")
    parser.add_argument("--out", default="reports/eval-langgraph-multi-role")
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument(
        "--concurrency", type=int, default=1,
        help="角色并发数；默认 1，避免长输出同时请求导致超时",
    )
    parser.add_argument("--limit", type=int)
    parser.add_argument(
        "--reference",
        default="reports/eval-formal-v2-baseline-d/evaluation.json",
        help="已有的 baseline + D evaluation.json，用于同 case 配对",
    )
    args = parser.parse_args()
    result = asyncio.run(run(
        args.dataset, args.out, repeats=args.repeats, limit=args.limit,
        concurrency=args.concurrency, reference_path=args.reference,
    ))
    print(json.dumps(result["metrics"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()