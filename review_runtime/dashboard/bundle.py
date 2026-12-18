"""把 trace / 报告 / 实验产物打包成控制台可直接消费的 JSON。

设计目标：
- 只读，不修改任何运行产物；
- 零第三方依赖，标准库即可；
- 导出前对 key/token/Authorization 等敏感串做脱敏；
- 同时支持本地服务实时读取与静态 bundle.js（file:// 双击打开）。
"""

from __future__ import annotations

import csv
import json
import re
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

MAX_STR_CHARS = 20_000
MAX_RECORDS_PER_RUN = 3_000

_SENSITIVE_KEY = re.compile(
    r"(?i)(api[_-]?key|authorization|access[_-]?token|secret|password|"
    r"llm_api_key|github_token)"
)
_SECRET_VALUE = re.compile(
    r"(?i)((?:api[_-]?key|authorization|token|secret|password)"
    r"[\"'\s:=]{1,4})([^\s,\"'}]{6,})"
)
_SK_KEY = re.compile(r"(?<![A-Za-z0-9_-])sk-[A-Za-z0-9_\-]{8,}")
_BEARER = re.compile(r"Bearer\s+[A-Za-z0-9._\-]{8,}")

PROVENANCE_LABELS = {
    "deterministic_replay": ("脚本回放", "warn"),
    "synthetic_live_model": ("合成数据 + 真实模型", "group"),
    "live": ("真实模型运行", "ok"),
    "live_labeled": ("真实模型 / 已标注", "ok"),
    "real_pr_demo": ("真实 PR 演示", "group"),
    "fault_injection": ("故障注入测试", "bad"),
    "offline_demo": ("离线演示", "neutral"),
    "local_or_ci": ("本地 / CI 运行", "neutral"),
    "unknown": ("未分类数据", "neutral"),
}

PROVENANCE_DESCRIPTIONS = {
    "deterministic_replay": "模型响应来自固定脚本或回放夹具，用于验证 Runtime 状态机、工具分发、预算、恢复和聚合，不代表真实模型准确率。",
    "synthetic_live_model": "输入是合成代码片段，但由真实模型生成；可观察模型行为，仍不等同于真实 PR 分布。",
    "live": "使用真实模型运行；是否有人工标签、能否计算严格召回率取决于对应数据集。",
    "live_labeled": "使用真实模型和带人工标签的数据集；结论仍需结合样本量、重复次数和置信区间。",
    "real_pr_demo": "来自真实 PR 的集成演示；若没有逐条人工标注，不能直接计算严格召回率或精确率。",
    "fault_injection": "主动注入故障以验证解析容错、退避、权限、幂等和熔断等恢复能力，不是业务代码缺陷列表。",
    "offline_demo": "为页面演示生成的协议/报告回放数据，不对应一次真实模型评审。",
    "local_or_ci": "由本地 CLI、测试或 GitHub Actions 产生；是否调用真实模型取决于运行时密钥和配置。",
    "unknown": "缺少明确来源元数据，使用时请结合原始文件和运行配置判断。",
}


def provenance(mode: str, description: str | None = None) -> dict[str, str]:
    label, tone = PROVENANCE_LABELS.get(mode, PROVENANCE_LABELS["unknown"])
    return {
        "mode": mode,
        "label": label,
        "tone": tone,
        "description": description or PROVENANCE_DESCRIPTIONS.get(
            mode, PROVENANCE_DESCRIPTIONS["unknown"]
        ),
    }


def _path_text(*values: Any) -> str:
    return " ".join(str(value or "") for value in values).replace("\\", "/").lower()



def _now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def redact(value: Any) -> Any:
    """递归脱敏 dict/list/str 中的密钥。"""
    if isinstance(value, dict):
        cleaned: dict[str, Any] = {}
        for key, item in value.items():
            if isinstance(key, str) and _SENSITIVE_KEY.search(key):
                cleaned[key] = "***REDACTED***" if item else item
            else:
                cleaned[key] = redact(item)
        return cleaned
    if isinstance(value, list):
        return [redact(item) for item in value]
    if isinstance(value, str):
        # 先处理带固定前缀的凭据，避免通用键值正则只吃掉 "Bearer" 一词
        text = _BEARER.sub("Bearer ***REDACTED***", value)
        text = _SK_KEY.sub("sk-***REDACTED***", text)
        text = _SECRET_VALUE.sub(r"\1***REDACTED***", text)
        return text
    return value


def _cap(text: str) -> str:
    if len(text) <= MAX_STR_CHARS:
        return text
    return text[:MAX_STR_CHARS] + f"\n…[截断，共 {len(text)} 字符]"


def _read_json(path: Path) -> Any | None:
    try:
        with path.open("r", encoding="utf-8") as stream:
            return json.load(stream)
    except (OSError, json.JSONDecodeError):
        return None


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    try:
        with path.open("r", encoding="utf-8") as stream:
            for line in stream:
                line = line.strip()
                if not line:
                    continue
                try:
                    records.append(json.loads(line))
                except json.JSONDecodeError:
                    records.append({"type": "_parse_error", "raw": _cap(line)})
                if len(records) >= MAX_RECORDS_PER_RUN:
                    break
    except OSError:
        return []
    return records


def _group_of(run_id: str) -> str | None:
    tail = run_id.rsplit("-", 1)[-1].lower()
    if tail in {"a", "b", "c", "d", "dprime", "dprecision"}:
        if tail == "dprime":
            return "D'"
        if tail == "dprecision":
            return "Dprecision"
        return tail.upper()
    return None


def _slim_response(record: dict[str, Any]) -> dict[str, Any]:
    response = record.get("response") or {}
    tool_calls = []
    for call in response.get("tool_calls") or []:
        args = call.get("args")
        tool_calls.append({
            "name": call.get("name"),
            "args": _cap(json.dumps(args, ensure_ascii=False))
            if args is not None else None,
        })
    return {
        "step": record.get("step"),
        "role": record.get("role"),
        "at": record.get("timestamp") or record.get("ts"),
        "content": _cap(response.get("content") or "") or None,
        "tool_calls": tool_calls,
        "input_tokens": response.get("input_tokens"),
        "output_tokens": response.get("output_tokens"),
    }


def _slim_checkpoint(record: dict[str, Any]) -> dict[str, Any]:
    state = record.get("state") or {}
    board = record.get("board") or {}
    return {
        "step": state.get("step"),
        "phase": state.get("phase"),
        "state": state,
        "decisions": board.get("decisions") or [],
        "conflicts": board.get("conflicts") or [],
        "counts": {
            "hunks": len(board.get("hunks") or []),
            "findings": len(board.get("findings") or []),
            "verdicts": len(board.get("verdicts") or []),
            "conflicts": len(board.get("conflicts") or []),
        },
        "findings": board.get("findings") or [],
        "verdicts": board.get("verdicts") or [],
    }


def parse_trace(path: Path, source: str) -> dict[str, Any]:
    """解析单个 run 的 JSONL，生成列表摘要 + 详情。"""
    records = _read_jsonl(path)
    run_id = path.stem
    events: list[dict[str, Any]] = []
    responses: list[dict[str, Any]] = []
    checkpoints: list[dict[str, Any]] = []

    for record in records:
        kind = record.get("type")
        if kind == "trace_event":
            event = record.get("event") or {}
            events.append(event)
        elif kind == "llm_response":
            responses.append(_slim_response(record))
        elif kind == "checkpoint":
            checkpoints.append(_slim_checkpoint(record))

    series = [{
        "step": event.get("step"),
        "role": event.get("role"),
        "phase": event.get("phase"),
        "tool": event.get("tool"),
        "watermark": event.get("context_watermark"),
        "budget": event.get("budget_level"),
        "input_tokens": event.get("input_tokens"),
        "output_tokens": event.get("output_tokens"),
        "latency_ms": event.get("latency_ms"),
        "error_code": event.get("error_code"),
        "error": event.get("error") or event.get("message"),
        "at": event.get("timestamp") or event.get("ts"),
        "result_size": event.get("result_size"),
        "args_hash": event.get("args_hash"),
    } for event in events]

    tools: dict[str, dict[str, Any]] = {}
    errors: list[dict[str, Any]] = []
    roles: set[str] = set()
    total_in = total_out = 0
    peak_watermark = 0.0
    for event in events:
        role = event.get("role")
        if role:
            roles.add(str(role))
        total_in += int(event.get("input_tokens") or 0)
        total_out += int(event.get("output_tokens") or 0)
        wm = event.get("context_watermark")
        if isinstance(wm, (int, float)):
            peak_watermark = max(peak_watermark, float(wm))
        name = event.get("tool")
        if name:
            stat = tools.setdefault(str(name), {
                "tool": name, "calls": 0, "errors": 0,
                "total_latency_ms": 0.0, "max_result_size": 0,
            })
            stat["calls"] += 1
            stat["total_latency_ms"] += float(event.get("latency_ms") or 0)
            stat["max_result_size"] = max(
                stat["max_result_size"], int(event.get("result_size") or 0)
            )
            if event.get("error_code"):
                stat["errors"] += 1
                errors.append({
                    "step": event.get("step"),
                    "role": role,
                    "tool": name,
                    "error_code": event.get("error_code"),
                    "latency_ms": event.get("latency_ms"),
                })

    stop_reason = None
    final_step = None
    if checkpoints:
        last_state = checkpoints[-1].get("state") or {}
        stop_reason = last_state.get("stop_reason")
        final_step = last_state.get("step")
    if not stop_reason:
        for event in reversed(events):
            if event.get("phase") == "FINISH":
                stop_reason = event.get("budget_level") or "finished"
                break

    mtime = datetime.fromtimestamp(path.stat().st_mtime, tz=UTC)
    return {
        "id": run_id,
        "source": source,
        "group": _group_of(run_id),
        "trace_file": str(path),
        "updated_at": mtime.isoformat(timespec="seconds"),
        "summary": {
            "steps": final_step or (series[-1]["step"] if series else None),
            "events": len(events),
            "llm_calls": len(responses),
            "checkpoints": len(checkpoints),
            "roles": sorted(roles),
            "stop_reason": stop_reason,
            "input_tokens": total_in,
            "output_tokens": total_out,
            "peak_watermark": round(peak_watermark, 4),
            "errors": len(errors),
            "board_counts": (checkpoints[-1].get("counts") if checkpoints else None),
        },
        "series": series,
        "tools": sorted(tools.values(), key=lambda item: -item["calls"]),
        "errors": errors,
        "responses": responses,
        "checkpoints": checkpoints,
        "raw_record_count": len(records),
    }


def _find_traces(root: Path) -> list[Path]:
    candidates = [root / ".review_data", root / "traces"]
    files: list[Path] = []
    for base in candidates:
        if not base.exists():
            continue
        if base.name == "traces":
            # evaluate.py 把 trace 写到 traces/eval-*/run.jsonl。
            files.extend(base.rglob("*.jsonl"))
        else:
            files.extend(base.rglob("traces/*.jsonl"))
            files.extend(base.glob("traces/*.jsonl"))
    # 去重并排除临时目录
    unique = {p.resolve(): p for p in files if p.is_file()}
    return sorted(unique.values(), key=lambda p: p.stat().st_mtime, reverse=True)


def _find_reports(root: Path) -> list[Path]:
    reports_dir = root / "reports"
    if not reports_dir.exists():
        return []
    return [
        p for p in reports_dir.rglob("*.json")
        if p.is_file() and ".data" not in p.parts
    ]


def _message_text(message: dict[str, Any]) -> str | None:
    parts = message.get("parts") if isinstance(message, dict) else None
    if not isinstance(parts, list):
        return None
    for part in parts:
        if isinstance(part, dict) and isinstance(part.get("text"), str):
            return _cap(part["text"])
    return None


def _slim_a2a_task(data: dict[str, Any], path: Path) -> dict[str, Any]:
    status = data.get("status") or {}
    metadata = data.get("metadata") or {}
    history = []
    for message in data.get("history") or []:
        if not isinstance(message, dict):
            continue
        data_kinds = []
        for part in message.get("parts") or []:
            if isinstance(part, dict) and part.get("kind") == "data":
                payload = part.get("data")
                if isinstance(payload, dict):
                    data_kinds.append({
                        "keys": list(payload.keys())[:12],
                        "findings": len(payload.get("findings") or []),
                        "stop_reason": payload.get("stop_reason"),
                    })
        history.append({
            "role": message.get("role"),
            "message_id": message.get("messageId"),
            "text": _message_text(message),
            "data": data_kinds,
        })
    return {
        "id": data.get("id") or path.stem,
        "context_id": data.get("contextId"),
        "state": status.get("state"),
        "timestamp": status.get("timestamp"),
        "message": _message_text(status.get("message") or {}),
        "run_id": metadata.get("run_id"),
        "group": metadata.get("group"),
        "artifacts": [
            {"name": a.get("name"), "artifact_id": a.get("artifactId")}
            for a in data.get("artifacts") or [] if isinstance(a, dict)
        ],
        "history": history[-20:],
        "history_total": len(data.get("history") or []),
        "file": str(path),
        "provenance": provenance(
            "offline_demo" if "protocol_demo" in _path_text(path) else "local_or_ci",
            "A2A 任务状态和 Artifact 来自真实任务状态机；若由演示脚本生成，评审结论为报告回放。",
        ),
    }


def classify_experiment(data: dict[str, Any], rel_path: str) -> dict[str, str]:
    explicit = data.get("evaluation_mode")
    if explicit in PROVENANCE_LABELS:
        return provenance(str(explicit))

    text = _path_text(
        rel_path,
        data.get("warning"),
        data.get("dataset"),
        data.get("model"),
    )
    if "fault" in text:
        mode = "fault_injection"
    elif data.get("is_real_model") is False or "样例数据" in text or "fixture" in text:
        mode = "deterministic_replay"
    elif "expanded_synthetic" in text or "/demo/" in text or "synthetic" in text:
        # 历史文件虽然可能写着 synthetic，但实际 runner 仍使用回放客户端。
        mode = "deterministic_replay"
    elif "使用者提供的数据集" in text or data.get("is_real_model") is True:
        mode = "live_labeled"
    else:
        mode = "unknown"
    return provenance(mode)


def classify_run(run: dict[str, Any], replay_ids: set[str] | None = None) -> dict[str, str]:
    explicit = (run.get("provenance") or {}).get("mode")
    if explicit in PROVENANCE_LABELS:
        return provenance(str(explicit))

    text = _path_text(
        run.get("trace_file"),
        run.get("report_path"),
        run.get("id"),
        run.get("source"),
    )
    if "protocol_demo" in text or "demo_protocol" in text:
        return provenance("offline_demo", "MCP/A2A 协议演示；评审报告来自回放或桩函数。")
    if "demo_console" in text or "/demo/" in text or "expanded_synthetic" in text:
        return provenance("deterministic_replay")
    if run.get("id") in (replay_ids or set()):
        return provenance("deterministic_replay")
    if run.get("report"):
        report = run.get("report") or {}
        report_mode = report.get("evaluation_mode")
        if not report_mode:
            report_mode = (report.get("metadata") or {}).get("evaluation_mode")
        if report_mode in PROVENANCE_LABELS:
            return provenance(str(report_mode))
    return provenance("local_or_ci")


def _read_csv(path: Path) -> dict[str, Any]:
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            rows = list(reader)
            return {"columns": reader.fieldnames or [], "rows": rows}
    except OSError:
        return {"columns": [], "rows": []}


def _fault_definitions() -> dict[str, dict[str, Any]]:
    try:
        from review_runtime.evals.faults import load_faults

        return {str(item.get("fault_key")): item for item in load_faults()}
    except Exception:
        return {}


def _read_fault_matrix(path: Path) -> dict[str, Any]:
    matrix = _read_csv(path)
    definitions = _fault_definitions()
    passed = 0
    for row in matrix.get("rows", []):
        definition = definitions.get(row.get("fault_key"), {})
        row["title_zh"] = definition.get("title_zh")
        row["scenario_zh"] = definition.get("scenario_zh")
        row["expected_zh"] = definition.get("expected_zh")
        try:
            row["passed"] = float(row.get("recovery_rate") or 0) >= 1.0
        except (TypeError, ValueError):
            row["passed"] = False
        if row["passed"]:
            passed += 1
    matrix["definitions"] = definitions
    matrix["passed_count"] = passed
    matrix["total_count"] = len(matrix.get("rows", []))
    matrix["provenance"] = provenance("fault_injection")
    return matrix


def agent_flow(run: dict[str, Any]) -> dict[str, Any] | None:
    """把 trace 事件压缩成面向人的多 Agent 协作步骤。"""
    summary = run.get("summary") or {}
    roles = set(summary.get("roles") or [])
    required = {
        "orchestrator", "bug_hunter", "security_auditor",
        "style_perf_auditor", "verifier",
    }
    if not required.issubset(roles):
        return None

    series = run.get("series") or []
    responses = run.get("responses") or []
    role_steps: dict[str, int] = {}
    tool_call_count = 0
    verification_count = 0
    cumulative_tokens = 0.0
    error_by_step: dict[Any, dict[str, Any]] = {}
    budget_by_step: dict[Any, str] = {}

    for event in series:
        role = str(event.get("role") or "unknown")
        role_steps[role] = role_steps.get(role, 0) + 1
        if event.get("tool"):
            tool_call_count += 1
            if "verif" in str(event.get("tool")).lower():
                verification_count += 1
        cumulative_tokens += float(
            event.get("input_tokens") or 0
        ) + float(event.get("output_tokens") or 0)
        if event.get("error_code") or event.get("error"):
            error_by_step[event.get("step")] = event
        if event.get("budget"):
            budget_by_step[event.get("step")] = str(event.get("budget"))

    timeline: list[dict[str, Any]] = []
    source_steps = responses if responses else [
        event for event in series
        if event.get("tool") or event.get("error_code")
        or event.get("phase") not in (None, "LLM_CALL")
    ]
    for item in source_steps[-120:]:
        step_no = item.get("step")
        error_event = error_by_step.get(step_no, {})
        tool_names: list[str] = []
        if item.get("tool"):
            tool_names.append(str(item.get("tool")))
        for call in item.get("tool_calls") or []:
            name = call.get("name") if isinstance(call, dict) else None
            if name:
                tool_names.append(str(name))
        text = item.get("content") or item.get("text")
        error_text = item.get("error") or error_event.get("error")
        error_code = item.get("error_code") or error_event.get("error_code")
        if error_code and not error_text:
            error_text = str(error_code)
        timeline.append({
            "step": step_no,
            "at": item.get("at"),
            "role": item.get("role") or "unknown",
            "tool": ", ".join(dict.fromkeys(tool_names)) or None,
            "text": _cap(str(text)) if text else None,
            "error": _cap(str(error_text)) if error_text else None,
            "budget_level": item.get("budget")
            or budget_by_step.get(step_no)
            or "normal",
        })

    board_counts = summary.get("board_counts") or {}
    finding_count = summary.get("findings")
    if finding_count is None:
        finding_count = board_counts.get("findings")
    verdict_count = summary.get("verdicts")
    if verdict_count is None:
        verdict_count = board_counts.get("verdicts")
    return {
        "run_id": run.get("id"),
        "source": run.get("source"),
        "group": run.get("group"),
        "updated_at": run.get("updated_at"),
        "stop_reason": summary.get("stop_reason"),
        "roles": sorted(roles | set(role_steps)),
        "role_steps": role_steps,
        "step_count": summary.get("llm_calls") or len(timeline),
        "tool_call_count": tool_call_count,
        "verification_count": verification_count,
        "cumulative_tokens": (
            summary.get("input_tokens", 0) + summary.get("output_tokens", 0)
            or cumulative_tokens
        ),
        "steps": timeline,
        "finding_count": finding_count or 0,
        "findings": finding_count or 0,
        "verdict_count": verdict_count or 0,
        "verdicts": verdict_count or 0,
        "conflicts": summary.get("conflicts", board_counts.get("conflicts")),
        "provenance": run.get("provenance") or provenance("local_or_ci"),
    }


def scan_root(label: str, root: Path) -> dict[str, Any]:
    root = root.resolve()
    runs: list[dict[str, Any]] = []
    reports_by_id: dict[str, dict[str, Any]] = {}

    for trace_path in _find_traces(root):
        try:
            runs.append(parse_trace(trace_path, label))
        except Exception as exc:  # 单个坏文件不应拖垮整个控制台
            runs.append({
                "id": trace_path.stem,
                "source": label,
                "trace_file": str(trace_path),
                "parse_error": f"{type(exc).__name__}: {exc}",
            })

    experiments: list[dict[str, Any]] = []
    comparisons: list[dict[str, Any]] = []
    for report_path in _find_reports(root):
        rel = report_path.relative_to(root).as_posix()
        name = report_path.name.lower()
        data = _read_json(report_path)
        if data is None:
            continue
        if name == "experiments.json":
            experiments.append({
                "path": rel,
                "data": data,
                "provenance": classify_experiment(data, rel),
            })
        elif "comparison" in name:
            comparisons.append({"path": rel, "data": data})
        elif name.startswith("review") and isinstance(data, dict):
            run_id = data.get("run_id") or report_path.stem
            reports_by_id[str(run_id)] = {"path": rel, "data": data}

    faults = None
    faults_path = root / "reports" / "faults.csv"
    if faults_path.exists():
        faults = _read_fault_matrix(faults_path)

    audit: list[dict[str, Any]] = []
    context_events: list[dict[str, Any]] = []
    protocol_events: list[dict[str, Any]] = []
    a2a_tasks: list[dict[str, Any]] = []
    event_roots = [root / ".review_data", root / "reports"]
    for event_root in event_roots:
        if not event_root.exists():
            continue
        for audit_path in event_root.rglob("audit.jsonl"):
            audit.extend(_read_jsonl(audit_path))
        for context_path in event_root.rglob("context.jsonl"):
            context_events.extend(_read_jsonl(context_path))
        for protocol_path in event_root.rglob("protocol.jsonl"):
            protocol_events.extend(_read_jsonl(protocol_path))
        for task_path in event_root.rglob("a2a-tasks/*.json"):
            task_data = _read_json(task_path)
            if isinstance(task_data, dict):
                a2a_tasks.append(_slim_a2a_task(task_data, task_path))
    a2a_tasks.sort(key=lambda t: t.get("timestamp") or "", reverse=True)

    # 把最终报告合并进 run 摘要
    for run in runs:
        report = reports_by_id.pop(run["id"], None)
        if report is None and run.get("group"):
            base = run["id"]
            for suffix in (f"-{run['group'].lower()}",):
                if base.endswith(suffix):
                    report = reports_by_id.pop(base[: -len(suffix)], None)
                    break
        if report:
            run["report_path"] = report["path"]
            data = report["data"]
            run["report"] = data
            if data.get("group"):
                run["group"] = data["group"]
            metrics = data.get("metrics") or {}
            summary = run.setdefault("summary", {})
            summary.update({
                "stop_reason": data.get("stop_reason")
                or summary.get("stop_reason"),
                "findings": len(data.get("findings") or []),
                "verdicts": len(data.get("verdicts") or []),
                "conflicts": len(data.get("conflicts") or []),
                "metrics": metrics,
            })
        else:
            run["report"] = None

    # 没有 trace、但有最终报告的 run 也展示（例如只保留了 CI 产物）
    for run_id, report in reports_by_id.items():
        data = report["data"]
        if not isinstance(data, dict) or "findings" not in data:
            continue
        metrics = data.get("metrics") or {}
        runs.append({
            "id": run_id,
            "source": label,
            "group": data.get("group") or _group_of(run_id),
            "report_path": report["path"],
            "report": data,
            "trace_file": None,
            "summary": {
                "stop_reason": data.get("stop_reason"),
                "findings": len(data.get("findings") or []),
                "verdicts": len(data.get("verdicts") or []),
                "conflicts": len(data.get("conflicts") or []),
                "steps": metrics.get("steps"),
                "cumulative_tokens": metrics.get("cumulative_tokens"),
                "context_peak_tokens": metrics.get("context_peak_tokens"),
                "false_positive_intercepted":
                    metrics.get("false_positive_intercepted"),
                "metrics": metrics,
            },
        })

    replay_ids = {
        str(item.get("run_id"))
        for experiment in experiments
        if experiment.get("provenance", {}).get("mode") == "deterministic_replay"
        for item in (experiment.get("data") or {}).get("runs") or []
        if item.get("run_id")
    }
    for run in runs:
        run["provenance"] = classify_run(run, replay_ids)

    runs.sort(key=lambda item: item.get("updated_at") or "", reverse=True)
    return {
        "label": label,
        "root": str(root),
        "runs": runs,
        "experiments": experiments,
        "comparisons": comparisons,
        "faults": faults,
        "audit": audit,
        "context_events": context_events,
        "protocol_events": protocol_events,
        "a2a_tasks": a2a_tasks,
    }


def build_bundle(roots: Iterable[str | Path]) -> dict[str, Any]:
    """扫描多个项目根目录，返回可序列化的完整 bundle。"""
    resolved_roots = [Path(root).resolve() for root in roots] or [Path.cwd().resolve()]
    scanned = [scan_root(root.name or str(root), root) for root in resolved_roots]
    bundle: dict[str, Any] = {
        "generated_at": _now_iso(),
        "roots": [
            {"label": item["label"], "path": item["root"]}
            for item in scanned
        ],
        "runs": [],
        "agent_flows": [],
        "experiments": [],
        "comparisons": [],
        "faults": [],
        "audit": [],
        "context_events": [],
        "protocol_events": [],
        "a2a_tasks": [],
    }
    for item in scanned:
        for run in item["runs"]:
            run["source_root"] = item["root"]
            bundle["runs"].append(run)
            flow = agent_flow(run)
            if flow is not None:
                bundle["agent_flows"].append(flow)
        for experiment in item["experiments"]:
            experiment["source"] = item["label"]
            bundle["experiments"].append(experiment)
        for comparison in item["comparisons"]:
            comparison["source"] = item["label"]
            bundle["comparisons"].append(comparison)
        if item["faults"]:
            bundle["faults"].append({
                "source": item["label"], **item["faults"],
            })
        for record in item["audit"]:
            record["source"] = item["label"]
            bundle["audit"].append(record)
        for record in item["context_events"]:
            record["source"] = item["label"]
            bundle["context_events"].append(record)
        for record in item["protocol_events"]:
            record["source"] = item["label"]
            bundle["protocol_events"].append(record)
        for task in item["a2a_tasks"]:
            task["source"] = item["label"]
            bundle["a2a_tasks"].append(task)

    bundle["runs"].sort(
        key=lambda run: run.get("updated_at")
        or (run.get("summary") or {}).get("stop_reason")
        or "",
        reverse=True,
    )
    flow_priority = {
        "live_labeled": 0,
        "real_pr_demo": 1,
        "synthetic_live_model": 2,
        "local_or_ci": 3,
        "offline_demo": 4,
        "deterministic_replay": 5,
        "fault_injection": 6,
        "unknown": 7,
    }
    bundle["agent_flows"].sort(
        key=lambda flow: flow.get("updated_at") or "",
        reverse=True,
    )
    bundle["agent_flows"].sort(
        key=lambda flow: flow_priority.get(
            str((flow.get("provenance") or {}).get("mode") or "unknown"), 8
        )
    )
    bundle["agent_flows"] = bundle["agent_flows"][:30]
    return redact(bundle)


def write_bundle(roots: Iterable[str | Path], out_path: str | Path) -> Path:
    """写出 bundle.json 与可被 file:// 直接加载的 bundle.js。"""
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    bundle = build_bundle(roots)
    out.write_text(
        json.dumps(bundle, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    js_path = out.with_suffix(".js")
    js_path.write_text(
        "window.REVIEW_BUNDLE = "
        + json.dumps(bundle, ensure_ascii=False)
        + ";\n",
        encoding="utf-8",
    )
    return out
