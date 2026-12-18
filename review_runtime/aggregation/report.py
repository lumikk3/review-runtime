from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path

from review_runtime.config import CONFIDENCE_THRESHOLD, DEDUP_IOU_THRESHOLD
from review_runtime.models import (
    Blackboard,
    Finding,
    ReviewReport,
    RunState,
    Verdict,
)

_SEVERITY_RANK = {"nit": 0, "minor": 1, "major": 2, "blocker": 3}


def iou(a: Finding, b: Finding) -> float:
    if a.file != b.file:
        return 0.0
    intersection = max(
        0, min(a.line_end, b.line_end) - max(a.line_start, b.line_start) + 1
    )
    union = max(a.line_end, b.line_end) - min(a.line_start, b.line_start) + 1
    return intersection / union if union else 0.0


def is_duplicate(a: Finding, b: Finding) -> bool:
    return (
        a.category == b.category and iou(a, b) > DEDUP_IOU_THRESHOLD
    ) or bool(a.rule_id and a.rule_id == b.rule_id and a.file == b.file)


def apply_precision_filters(findings: list[Finding]) -> list[Finding]:
    """Dprecision 消融：去掉 style 噪音，并合并同区的 security/bug 重复判断。"""
    filtered = [finding for finding in findings if finding.category != "style"]
    bugs = [finding for finding in filtered if finding.category == "bug"]
    merged: list[Finding] = []
    for finding in filtered:
        if finding.category == "security" and any(
            bug.file == finding.file
            and iou(finding, bug) > 0.5
            and _SEVERITY_RANK[finding.severity] <= _SEVERITY_RANK[bug.severity]
            for bug in bugs
        ):
            continue
        merged.append(finding)
    return merged


def _conflict_label(conflict: object) -> str:
    """冲突条目可能是 dict，也可能是模型直接吐出来的字符串，这里统一取个可读标签。"""
    if isinstance(conflict, dict):
        for key in ("finding_id", "id", "type"):
            value = conflict.get(key)
            if value:
                return str(value)
        return "unknown"
    return str(conflict)


def _as_conflict_dict(item: object) -> dict:
    """ReviewReport 要求每个冲突都是字典，这里把模型吐出来的野数据兜住。"""
    if isinstance(item, dict):
        entry = dict(item)
        if not entry.get("finding_id"):
            entry["finding_id"] = str(
                entry.get("id") or entry.get("type") or "unknown"
            )
        return entry
    return {"finding_id": str(item)}


def _conflict(finding: Finding, verdicts: list[Verdict]) -> dict:
    return {
        "finding_id": finding.id,
        "status": "needs_human",
        "finding_evidence": finding.evidence,
        "evidence": [
            {
                "status": verdict.status,
                "code_exists": verdict.code_exists,
                "trigger_valid": verdict.trigger_valid,
                "fix_safe": verdict.fix_safe,
                "reason": verdict.reason,
            }
            for verdict in verdicts
        ],
    }


def resolve_conflicts(findings: list[Finding],
                      verdicts: list[Verdict]) -> tuple[list[Finding], list[dict]]:
    groups: list[list[Finding]] = []
    for finding in findings:
        group = next(
            (items for items in groups if is_duplicate(finding, items[0])), None
        )
        if group is None:
            groups.append([finding])
        else:
            group.append(finding)

    resolved = []
    conflicts = []
    for group in groups:
        canonical = group[0].model_copy(deep=True)
        canonical.severity = max(
            (finding.severity for finding in group),
            key=lambda severity: _SEVERITY_RANK[severity],
        )
        canonical.confidence = max(finding.confidence for finding in group)
        if canonical.confidence < CONFIDENCE_THRESHOLD:
            canonical.severity = "nit"
        finding_ids = {finding.id for finding in group}
        related = [verdict for verdict in verdicts if verdict.finding_id in finding_ids]
        statuses = {verdict.status for verdict in related}
        if len(statuses) > 1:
            conflicts.append(_conflict(canonical, related))
            for verdict in related:
                verdict.status = "needs_human"
        elif statuses == {"refuted"}:
            continue
        resolved.append(canonical)
    return resolved, conflicts


def render_markdown(report: ReviewReport) -> str:
    lines = [
        f"# 代码评审报告 {report.run_id}",
        "",
        f"- 实验组：{report.group}",
        f"- 停止原因：{report.stop_reason}",
        f"- Finding 数：{len(report.findings)}",
        f"- 冲突数：{len(report.conflicts)}",
        "",
        "## Findings",
        "",
    ]
    if not report.findings:
        lines.append("无保留 finding。")
    for finding in report.findings:
        lines.extend([
            f"### {finding.severity} / {finding.category} / {finding.file}:{finding.line_start}-{finding.line_end}",
            "",
            f"- ID：`{finding.id}`",
            f"- 证据：{finding.evidence}",
            f"- 触发：{finding.trigger}",
            f"- 建议：{finding.suggestion}",
            f"- 置信度：{finding.confidence:.2f}",
            "",
        ])
    if report.conflicts:
        lines.extend(["## 待人工裁决", ""])
        for conflict in report.conflicts:
            lines.append(f"- `{_conflict_label(conflict)}`：needs_human")
    lines.extend(["", "## 指标", ""])
    for key, value in sorted(report.metrics.items()):
        lines.append(f"- {key}: {value}")
    return "\n".join(lines) + "\n"


def _dedupe_conflicts(items: Sequence[object]) -> list[dict]:
    """冲突可能重复出现；按归一化后的完整内容去重，保留首次顺序。"""
    seen: set[str] = set()
    result: list[dict] = []
    for item in items:
        normalized = _as_conflict_dict(item)
        key = json.dumps(
            normalized, ensure_ascii=False, sort_keys=True, default=str
        )
        if key not in seen:
            seen.add(key)
            result.append(normalized)
    return result


def build_report(state: RunState, board: Blackboard,
                 group: str) -> ReviewReport:
    findings, detected_conflicts = resolve_conflicts(board.findings, board.verdicts)
    # 去重后，被合并掉的 finding id 不应继续以 verdict 的形式出现在报告里；
    # 否则一个 finding 会看起来有两条 confirmed，指标也会被孤儿 verdict 污染。
    finding_ids = {finding.id for finding in findings}
    verdicts = [
        verdict for verdict in board.verdicts
        if verdict.finding_id in finding_ids
    ]
    conflicts = _dedupe_conflicts(board.conflicts)
    seen = {
        json.dumps(item, ensure_ascii=False, sort_keys=True, default=str)
        for item in conflicts
    }
    for item in detected_conflicts:
        normalized = _as_conflict_dict(item)
        key = json.dumps(
            normalized, ensure_ascii=False, sort_keys=True, default=str
        )
        if key not in seen:
            seen.add(key)
            conflicts.append(normalized)
    intercepted = {
        verdict.finding_id for verdict in board.verdicts
        if verdict.status in {"downgraded", "refuted"}
        and not (verdict.code_exists and verdict.trigger_valid and verdict.fix_safe)
    }
    report = ReviewReport(
        run_id=state.run_id,
        group=group,
        findings=findings,
        verdicts=verdicts,
        conflicts=conflicts,
        stop_reason=state.stop_reason or "completed",
        metrics={
            "steps": float(state.step),
            "cumulative_tokens": float(state.used_tokens),
            "context_peak_tokens": float(state.context_peak),
            "false_positive_intercepted": float(len(intercepted)),
        },
        metadata=dict(getattr(state, "metadata", {}) or {}),
    )
    return report


def write_report(report: ReviewReport, output_dir: str | Path = "reports") -> Path:
    """把报告落盘到显式目录；build_report 本身保持无副作用。"""
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    (output / f"{report.run_id}.json").write_text(
        json.dumps(report.model_dump(mode="json"), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    (output / f"{report.run_id}.md").write_text(
        render_markdown(report), encoding="utf-8"
    )
    return output
