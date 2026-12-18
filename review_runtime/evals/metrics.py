from __future__ import annotations

import argparse
import json
import math
from dataclasses import asdict
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel

from review_runtime.config import GROUP_CONFIGS
from review_runtime.evals.pricing import Pricing
from review_runtime.models import (
    Blackboard,
    Finding,
    Hunk,
    RunState,
    TraceEvent,
    Verdict,
)

SAMPLE_WARNING = "样例数据，非真实评测结果"
INPUT_USD_PER_MILLION = 0.15
OUTPUT_USD_PER_MILLION = 0.60
METRIC_KEYS = (
    "recall",
    "precision",
    "false_positive_rate",
    "negative_case_accuracy",
    "line_accuracy",
    "completion_rate",
    "hallucinated_findings",
    "context_peak_tokens",
    "cumulative_tokens",
    "cost_usd",
    "latency_p95_ms",
    "stuck_or_overflow_events",
    "label_count",
    "matched_label_count",
    "finding_count",
    "valid_finding_count",
    "line_accurate_count",
    "false_positive_count",
)
DEFAULT_DATASET = Path(__file__).with_name("dataset.yaml")
SAMPLE_DATASET = Path(__file__).with_name("fixtures") / "sample.yaml"
_CATEGORIES = {"bug", "security", "performance", "style"}
_SEVERITIES = {"blocker", "major", "minor", "nit"}


def _resolve_file(value: str | Path) -> Path:
    path = Path(value)
    if path.is_file():
        return path
    packaged = Path(__file__).resolve().parents[1] / path
    if packaged.is_file():
        return packaged
    raise FileNotFoundError(f"找不到数据文件：{value}")


def resolve_diff(diff_path: str, dataset_path: str | Path) -> Path:
    path = Path(diff_path)
    dataset = Path(dataset_path)
    candidates = (
        path,
        dataset.resolve().parent / path,
        Path(__file__).resolve().parents[1] / path,
    )
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise FileNotFoundError(f"找不到 case 的 diff 文件：{diff_path}")


def _validate_label(label: Any, case_id: str) -> None:
    required = {"file", "line_start", "line_end", "category", "severity"}
    if not isinstance(label, dict) or set(label) != required:
        raise ValueError(f"case {case_id!r} 的 label 必须且只能包含 {sorted(required)}")
    if not isinstance(label["file"], str) or not label["file"].strip():
        raise ValueError(f"case {case_id!r} 的 label.file 必须为非空字符串")
    if label["category"] not in _CATEGORIES:
        raise ValueError(f"case {case_id!r} 的 label.category 不合法")
    if label["severity"] not in _SEVERITIES:
        raise ValueError(f"case {case_id!r} 的 label.severity 不合法")
    starts = label["line_start"]
    ends = label["line_end"]
    if (
        isinstance(starts, bool) or isinstance(ends, bool)
        or not isinstance(starts, int) or not isinstance(ends, int)
        or starts < 1 or ends < starts
    ):
        raise ValueError(f"case {case_id!r} 的 label 行号区间不合法")


def load_dataset(path: str | Path = DEFAULT_DATASET) -> list[dict]:
    resolved = _resolve_file(path)
    payload = yaml.safe_load(resolved.read_text(encoding="utf-8")) or {}
    if not isinstance(payload, dict) or set(payload) != {"cases"}:
        raise ValueError("数据集顶层必须且只能包含 cases")
    cases = payload["cases"]
    if not isinstance(cases, list):
        raise ValueError("cases 必须为列表")
    seen = set()
    required = {"case_id", "diff_path", "labels", "is_negative"}
    for case in cases:
        if not isinstance(case, dict) or set(case) != required:
            raise ValueError(f"每个 case 必须且只能包含 {sorted(required)}")
        case_id = case["case_id"]
        if not isinstance(case_id, str) or not case_id.strip() or case_id in seen:
            raise ValueError(f"case_id 为空或重复：{case_id!r}")
        seen.add(case_id)
        if not isinstance(case["diff_path"], str) or not case["diff_path"].strip():
            raise ValueError(f"case {case_id!r} 的 diff_path 必须为非空字符串")
        resolve_diff(case["diff_path"], resolved)
        if not isinstance(case["labels"], list):
            raise ValueError(f"case {case_id!r} 的 labels 必须为列表")
        for label in case["labels"]:
            _validate_label(label, case_id)
        if not isinstance(case["is_negative"], bool):
            raise ValueError(f"case {case_id!r} 的 is_negative 必须为 bool")
    return cases


def load_cases(path: str | Path | None = None) -> tuple[list[dict], Path, bool]:
    if path is not None:
        # 显式传入的路径不存在时直接报错，避免 --dataset 拼错后静默评测样例数据。
        resolved = _resolve_file(path)
    else:
        try:
            resolved = _resolve_file(DEFAULT_DATASET)
        except FileNotFoundError:
            resolved = _resolve_file(SAMPLE_DATASET)
    cases = load_dataset(resolved)
    if not cases:
        import warnings

        warnings.warn(
            "数据集没有 case，回退到内置 sample.yaml；"
            "这通常意味着数据集文件没有写内容。",
            stacklevel=2,
        )
        resolved = _resolve_file(SAMPLE_DATASET)
        cases = load_dataset(resolved)
    is_sample = resolved.resolve() in {
        SAMPLE_DATASET.resolve(), DEFAULT_DATASET.resolve()
    }
    return cases, resolved, is_sample


def attach_run_snapshot(events: list[TraceEvent], state: RunState,
                        board: Blackboard,
                        findings: list[Finding] | None = None,
                        verdicts: list[Verdict] | None = None) -> None:
    if not events:
        return
    # 指标必须以最终 report 为准：report 会按 IoU 去重、丢弃 refuted、
    # 降级低置信度；直接用原始 board 会高估 finding_count/误报率。
    final_findings = board.findings if findings is None else findings
    final_verdicts = board.verdicts if verdicts is None else verdicts
    # TraceEvent 契约保持不变；终态事实只附加到同一 trace 的最后一个事件。
    events[-1].findings = [
        finding.model_dump(mode="json") for finding in final_findings
    ]
    events[-1].verdicts = [
        verdict.model_dump(mode="json") for verdict in final_verdicts
    ]
    events[-1].stop_reason = state.stop_reason
    events[-1].context_peak = state.context_peak
    events[-1].token_budget = state.token_budget


def _dict(value: Any) -> dict:
    if isinstance(value, dict):
        return value
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    return asdict(value)


def _snapshot_values(events: list[TraceEvent], name: str) -> list[dict]:
    values = []
    for event in events:
        for value in getattr(event, name, []):
            values.append(_dict(value))
    return values


def _overlaps(finding: dict, label: dict) -> bool:
    if finding["file"] != label["file"] or finding["category"] != label["category"]:
        return False
    return max(
        finding["line_start"], label["line_start"]
    ) <= min(finding["line_end"], label["line_end"])


def _covers(finding: dict, label: dict) -> bool:
    if finding["file"] != label["file"] or finding["category"] != label["category"]:
        return False
    intersection = max(
        0,
        min(finding["line_end"], label["line_end"])
        - max(finding["line_start"], label["line_start"])
        + 1,
    )
    label_lines = label["line_end"] - label["line_start"] + 1
    return bool(label_lines and intersection / label_lines >= 0.5)


def _score_findings(
    findings: list[dict],
    labels: list[dict],
    is_negative: bool | None = None,
) -> dict[str, float | int | None]:
    label_count = len(labels)
    matched_labels = {
        index for index, label in enumerate(labels)
        if any(_covers(finding, label) for finding in findings)
    }
    matched_label_count = len(matched_labels)
    finding_count = len(findings)
    valid_finding_count = sum(
        any(_overlaps(finding, label) for label in labels) for finding in findings
    )
    false_positive_count = finding_count - valid_finding_count
    line_accurate_count = sum(
        any(
            finding["file"] == label["file"]
            and finding["category"] == label["category"]
            and label["line_start"] <= finding["line_start"]
            and finding["line_end"] <= label["line_end"]
            for label in labels
        )
        for finding in findings
    )

    if is_negative is None:
        negative_accuracy = None
    elif is_negative:
        negative_accuracy = 1.0 if finding_count == 0 else 0.0
    else:
        negative_accuracy = None

    return {
        # 负例没有真实问题标签，recall 不适用；负例表现由 negative_case_accuracy 表达。
        "recall": (
            matched_label_count / label_count if label_count else None
        ),
        "precision": (
            valid_finding_count / finding_count if finding_count else None
        ),
        "false_positive_rate": (
            false_positive_count / finding_count if finding_count else 0.0
        ),
        "negative_case_accuracy": negative_accuracy,
        # 没有输出 finding 时，行号/类别合格率同样不适用，不能记成 0%。
        "line_accuracy": (
            line_accurate_count / finding_count if finding_count else None
        ),
        "label_count": label_count,
        "matched_label_count": matched_label_count,
        "finding_count": finding_count,
        "valid_finding_count": valid_finding_count,
        "line_accurate_count": line_accurate_count,
        "false_positive_count": false_positive_count,
    }


def score_findings(
    findings: list[dict | Finding],
    labels: list[dict],
    is_negative: bool | None = None,
) -> dict[str, float | int | None]:
    """只按最终 findings 与人工标签打分，不要求 trace。

    用于给已经落盘的 report JSON 补算 precision/recall；报告应已做过去重和
    Verifier 过滤，不能拿原始 board 充当最终结果。
    """
    return _score_findings([_dict(finding) for finding in findings], labels, is_negative)


def compute_metrics(
    events: list[TraceEvent],
    labels: list[dict],
    is_negative: bool | None = None,
    pricing: Pricing | None = None,
) -> dict[str, float | int | None]:
    findings = _snapshot_values(events, "findings")
    verdicts = _snapshot_values(events, "verdicts")
    core = _score_findings(findings, labels, is_negative)
    hallucinated = {
        verdict["finding_id"] for verdict in verdicts
        if verdict.get("code_exists") is False
    }
    has_verification = bool(verdicts) or any(
        getattr(event, "role", None) == "verifier" for event in events
    )
    peaks = []
    for event in events:
        peak = getattr(event, "context_peak", None)
        if peak is not None:
            peaks.append(float(peak))
        token_budget = getattr(event, "token_budget", None)
        if token_budget is not None:
            peaks.append(float(round(event.context_watermark * token_budget)))
    input_tokens = sum(event.input_tokens for event in events)
    output_tokens = sum(event.output_tokens for event in events)
    latencies = sorted(event.latency_ms for event in events)
    p95 = latencies[math.ceil(0.95 * len(latencies)) - 1] if latencies else 0.0
    stop_reasons = {}
    for event in events:
        reason = getattr(event, "stop_reason", None)
        if reason is not None:
            stop_reasons[event.run_id] = reason
    run_stop_reason = next(reversed(stop_reasons.values()), None)
    completed = run_stop_reason == "completed"
    quality = {
        "recall": core["recall"],
        "precision": core["precision"],
        "false_positive_rate": core["false_positive_rate"],
        "negative_case_accuracy": core["negative_case_accuracy"],
        "line_accuracy": core["line_accuracy"],
        "hallucinated_findings": (
            float(len(hallucinated)) if has_verification else None
        ),
    }
    if not completed:
        quality = dict.fromkeys(quality, None)

    cost = (
        pricing.cost(input_tokens, output_tokens)
        if pricing is not None
        else (
            input_tokens * INPUT_USD_PER_MILLION / 1_000_000
            + output_tokens * OUTPUT_USD_PER_MILLION / 1_000_000
        )
    )
    return {
        "recall": quality["recall"],
        "precision": quality["precision"],
        "false_positive_rate": quality["false_positive_rate"],
        "negative_case_accuracy": quality["negative_case_accuracy"],
        "line_accuracy": quality["line_accuracy"],
        "completion_rate": 1.0 if completed else 0.0,
        "hallucinated_findings": quality["hallucinated_findings"],
        "context_peak_tokens": float(max(peaks, default=0.0)),
        "cumulative_tokens": float(input_tokens + output_tokens),
        "cost_usd": cost,
        "latency_p95_ms": float(p95),
        "stuck_or_overflow_events": float(sum(
            reason in {"stuck", "budget_exceeded"}
            for reason in stop_reasons.values()
        )),
        "label_count": core["label_count"],
        "matched_label_count": core["matched_label_count"],
        "finding_count": core["finding_count"],
        "valid_finding_count": core["valid_finding_count"],
        "line_accurate_count": core["line_accurate_count"],
        "false_positive_count": core["false_positive_count"],
    }


def _events_from_trace(path: Path) -> tuple[list[TraceEvent], str]:
    records = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            records.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    events = [
        TraceEvent(**record["event"]) for record in records
        if record.get("type") == "trace_event"
    ]
    checkpoints = [
        record for record in records if record.get("type") == "checkpoint"
    ]
    if not events or not checkpoints:
        raise ValueError(f"trace 缺少事件或终态检查点：{path}")
    checkpoint = checkpoints[-1]
    state = RunState(**checkpoint["state"])
    board_data = checkpoint["board"]
    board = Blackboard(
        hunks=[Hunk(**hunk) for hunk in board_data["hunks"]],
        findings=[Finding(**finding) for finding in board_data["findings"]],
        verdicts=[Verdict(**verdict) for verdict in board_data["verdicts"]],
        decisions=board_data["decisions"],
        conflicts=board_data["conflicts"],
    )
    from review_runtime.aggregation.report import resolve_conflicts

    resolved, _ = resolve_conflicts(board.findings, board.verdicts)
    attach_run_snapshot(events, state, board, resolved, board.verdicts)
    return events, state.run_id


def main() -> None:
    parser = argparse.ArgumentParser(description="仅从 JSONL trace 与 labels 计算指标")
    parser.add_argument("--from-trace", required=True, help="trace JSONL 文件或目录")
    parser.add_argument("--dataset", help="标注数据集；空模板时回退到三条样例")
    args = parser.parse_args()

    from review_runtime.runtime.loop import _run_id

    cases, dataset_path, is_sample = load_cases(args.dataset)
    case_by_run = {}
    for case in cases:
        diff = resolve_diff(case["diff_path"], dataset_path).read_text(encoding="utf-8")
        for group in GROUP_CONFIGS:
            case_by_run[_run_id(diff, group)] = case

    source = Path(args.from_trace)
    paths = sorted(source.glob("*.jsonl")) if source.is_dir() else [source]
    if not paths or any(not path.is_file() for path in paths):
        raise FileNotFoundError(f"找不到 trace JSONL：{args.from_trace}")
    runs = []
    for path in paths:
        events, run_id = _events_from_trace(path)
        if run_id not in case_by_run:
            raise ValueError(f"trace {run_id!r} 无法匹配数据集中的 case 与实验组")
        case = case_by_run[run_id]
        runs.append({
            "run_id": run_id,
            "case_id": case["case_id"],
            "trace": str(path),
            "metrics": compute_metrics(
                events,
                case["labels"],
                bool(case.get("is_negative", len(case["labels"]) == 0)),
            ),
        })
    result = {
        "warning": SAMPLE_WARNING if is_sample else "使用者提供的数据集",
        "evaluation_mode": (
            "deterministic_replay" if is_sample else "live_labeled"
        ),
        "is_real_model": not is_sample,
        "metric_schema_version": 2,
        "dataset": str(dataset_path),
        "runs": runs,
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
