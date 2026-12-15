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
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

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
_SK_KEY = re.compile(r"sk-[A-Za-z0-9_\-]{8,}")
_BEARER = re.compile(r"Bearer\s+[A-Za-z0-9._\-]{8,}")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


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
    if tail in {"a", "b", "c", "d", "dprime"}:
        return "D'" if tail == "dprime" else tail.upper()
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

    mtime = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)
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
    }


def _read_csv(path: Path) -> dict[str, Any]:
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            rows = list(reader)
            return {"columns": reader.fieldnames or [], "rows": rows}
    except OSError:
        return {"columns": [], "rows": []}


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
            experiments.append({"path": rel, "data": data})
        elif "comparison" in name:
            comparisons.append({"path": rel, "data": data})
        elif name.startswith("review") and isinstance(data, dict):
            run_id = data.get("run_id") or report_path.stem
            reports_by_id[str(run_id)] = {"path": rel, "data": data}

    faults = None
    faults_path = root / "reports" / "faults.csv"
    if faults_path.exists():
        faults = _read_csv(faults_path)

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
    traced_ids = {run["id"] for run in runs}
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
    scanned = [scan_root(Path(root).name or str(root), Path(root))
               for root in roots]
    bundle = {
        "generated_at": _now_iso(),
        "roots": [
            {"label": item["label"], "path": item["root"]}
            for item in scanned
        ],
        "runs": [],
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
