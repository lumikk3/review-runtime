"""A2A（Agent2Agent）消息格式适配。

实现 AgentCard、Message、Task、Artifact，以及 message/send、message/stream、
tasks/get。任务持久化在本地 JSON；不包含 HTTP 传输与逐 token 推送。
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import re
import sys
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import review_runtime.tools  # noqa: F401
from review_runtime import __version__
from review_runtime.aggregation.report import render_markdown
from review_runtime.config import GROUP_CONFIGS, Config
from review_runtime.llm import create_client
from review_runtime.models import ReviewReport
from review_runtime.runtime.loop import _run_id, run_review
from review_runtime.runtime.observability import emit_protocol
from review_runtime.runtime.trace import TraceWriter

AGENT_NAME = "code-review-runtime"
AGENT_VERSION = __version__
SKILL_ID = "code-review"
PROTOCOL_VERSION = "0.3.0"
DEFAULT_GROUP = "A"
INPUT_MODES = ["application/json", "text/plain"]
OUTPUT_MODES = ["application/json", "text/markdown"]


class A2AError(Exception):
    """A2A 参数错误，code 使用 JSON-RPC 标准码（-32602 等）。"""

    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def agent_card(url: str = "http://localhost:8080/a2a") -> dict:
    return {
        "name": AGENT_NAME,
        "description": "对 unified diff 运行确定性代码评审的 Agent Runtime",
        "url": url,
        "version": AGENT_VERSION,
        "protocolVersion": PROTOCOL_VERSION,
        "preferredTransport": "JSONRPC",
        "capabilities": {
            "streaming": True,
            "pushNotifications": False,
            "stateTransitionHistory": True,
        },
        "defaultInputModes": INPUT_MODES,
        "defaultOutputModes": OUTPUT_MODES,
        "skills": [{
            "id": SKILL_ID,
            "name": "Unified diff 代码评审",
            "description": "解析 unified diff，输出结构化 Finding、Verdict、冲突与指标",
            "tags": ["code-review", "diff", "static-analysis"],
            "examples": ["评审这个 patch：<unified diff>"],
            "inputModes": INPUT_MODES,
            "outputModes": OUTPUT_MODES,
        }],
    }


def extract_request(message: Any) -> dict:
    if not isinstance(message, dict) or message.get("kind") != "message":
        raise A2AError(-32602, "message 必须是 A2A Message 对象")
    if message.get("role") != "user":
        raise A2AError(-32602, "message.role 必须是 user")
    message_id = message.get("messageId")
    if not isinstance(message_id, str) or not message_id.strip():
        raise A2AError(-32602, "message.messageId 必须是非空字符串")
    parts = message.get("parts")
    if not isinstance(parts, list) or not parts:
        raise A2AError(-32602, "message.parts 必须是非空数组")

    diff = None
    group = None
    for part in parts:
        if not isinstance(part, dict):
            continue
        if part.get("kind") == "data":
            data = part.get("data")
            if isinstance(data, dict) and isinstance(data.get("diff"), str):
                diff = data["diff"]
                if isinstance(data.get("group"), str):
                    group = data["group"]
        elif part.get("kind") == "text" and diff is None:
            text = part.get("text")
            if isinstance(text, str):
                diff = text

    metadata = message.get("metadata")
    if (
        group is None
        and isinstance(metadata, dict)
        and isinstance(metadata.get("group"), str)
    ):
        group = metadata["group"]
    if not isinstance(diff, str) or not diff.strip():
        raise A2AError(-32602, "parts 中没有可用的 diff（data.diff 或 text）")
    group = group or DEFAULT_GROUP
    if group not in GROUP_CONFIGS:
        raise A2AError(-32602, f"不支持的 group={group!r}")
    return {
        "message_id": message_id,
        "diff": diff,
        "group": group,
        "context_id": message.get("contextId"),
    }


def task_id_for(message_id: str, diff: str, group: str) -> str:
    value = f"{message_id}:{group}:{diff}"
    return f"task-{hashlib.sha256(value.encode('utf-8')).hexdigest()[:16]}"


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace(
        "+00:00", "Z"
    )


def _agent_message(task_id: str, text: str) -> dict:
    return {
        "kind": "message",
        "role": "agent",
        "messageId": f"{task_id}-status",
        "parts": [{"kind": "text", "text": text}],
    }


def _task(task_id: str, context_id: str, state: str, text: str,
          artifacts: list[dict], history: list[dict],
          metadata: dict | None = None) -> dict:
    task = {
        "kind": "task",
        "id": task_id,
        "contextId": context_id,
        "status": {
            "state": state,
            "timestamp": _now(),
            "message": _agent_message(task_id, text),
        },
        "artifacts": artifacts,
        "history": [*history, _agent_message(task_id, text)],
    }
    if metadata:
        task["metadata"] = metadata
    return task


def _artifacts(task_id: str, report: ReviewReport) -> list[dict]:
    return [
        {
            "artifactId": f"{task_id}-report",
            "name": "review-report.json",
            "parts": [{
                "kind": "data",
                "data": report.model_dump(mode="json"),
            }],
        },
        {
            "artifactId": f"{task_id}-summary",
            "name": "review-summary.md",
            "parts": [{"kind": "text", "text": render_markdown(report)}],
        },
    ]


def _state_for(stop_reason: str) -> str:
    if stop_reason == "completed":
        return "completed"
    if stop_reason == "needs_human":
        return "input-required"
    return "failed"


def _data_dir(data_dir: str | Path | None) -> Path:
    if data_dir is None:
        data_dir = os.getenv("REVIEW_DATA_DIR", "./.review_data")
    return Path(data_dir)


def _task_path(task_id: str, data_dir: str | Path | None) -> Path:
    return _data_dir(data_dir) / "a2a-tasks" / f"{task_id}.json"


def _save_task(task: dict, data_dir: str | Path | None) -> None:
    path = _task_path(task["id"], data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        temporary.write_text(
            json.dumps(task, ensure_ascii=False, indent=2, sort_keys=True),
            encoding="utf-8",
        )
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)

    metadata = task.get("metadata") or {}
    status = task.get("status") or {}
    message = status.get("message") or {}
    parts = message.get("parts") or []
    last_text = next(
        (p.get("text") for p in parts if isinstance(p, dict) and p.get("text")),
        None,
    )
    emit_protocol(
        protocol="a2a",
        direction="task-state",
        method="tasks/send",
        task_id=task.get("id"),
        context_id=task.get("contextId"),
        state=status.get("state"),
        run_id=metadata.get("run_id"),
        group=metadata.get("group"),
        artifacts=[a.get("name") for a in task.get("artifacts") or []],
        message=last_text,
        data_dir=_data_dir(data_dir),
    )


def _submitted_task(params: Any, data_dir: str | Path | None) -> tuple[dict, dict]:
    if not isinstance(params, dict):
        raise A2AError(-32602, "message 方法的 params 必须是对象")
    request = extract_request(params.get("message"))
    task_id = task_id_for(request["message_id"], request["diff"], request["group"])
    context_id = request["context_id"] or task_id
    run_id = _run_id(request["diff"], request["group"])
    task = _task(
        task_id, context_id, "submitted", "评审任务已提交", [],
        [params["message"]], {"run_id": run_id, "group": request["group"]},
    )
    _save_task(task, data_dir)
    return request, task


def _working_task(task: dict, data_dir: str | Path | None) -> dict:
    working = _task(
        task["id"], task["contextId"], "working", "评审正在执行", [],
        [task["history"][0]], task.get("metadata"),
    )
    _save_task(working, data_dir)
    return working


async def _execute_task(request: dict, task: dict,
                        data_dir: str | Path | None) -> dict:
    trace = TraceWriter(data_dir=_data_dir(data_dir))
    history = [task["history"][0]]
    metadata = task.get("metadata")
    run_id = metadata.get("run_id") if isinstance(metadata, dict) else None
    if not isinstance(run_id, str):
        run_id = f"a2a-{task['id']}"
    try:
        client = create_client(run_id, data_dir=trace.data_dir)
        config = Config(group=request["group"])
        report = await run_review(request["diff"], config, client, trace)
    except Exception as exc:  # 失败也要返回 A2A Task，不把异常抛给调用方
        final = _task(
            task["id"], task["contextId"], "failed", f"评审执行失败：{exc}",
            [], history, metadata,
        )
    else:
        text = (
            f"评审结束：stop_reason={report.stop_reason}，"
            f"findings={len(report.findings)}，conflicts={len(report.conflicts)}"
        )
        final = _task(
            task["id"], task["contextId"], _state_for(report.stop_reason), text,
            _artifacts(task["id"], report), history,
            {"run_id": report.run_id, "group": report.group},
        )
    _save_task(final, data_dir)
    return final


def _status_event(task: dict, final: bool) -> dict:
    return {
        "kind": "status-update",
        "taskId": task["id"],
        "contextId": task["contextId"],
        "status": task["status"],
        "final": final,
    }


def _artifact_event(task: dict, artifact: dict) -> dict:
    return {
        "kind": "artifact-update",
        "taskId": task["id"],
        "contextId": task["contextId"],
        "artifact": artifact,
        "append": False,
        "lastChunk": True,
    }


def tasks_get(params: Any, data_dir: str | Path | None = None) -> dict:
    if not isinstance(params, dict):
        raise A2AError(-32602, "tasks/get 的 params 必须是对象")
    task_id = params.get("id")
    if not isinstance(task_id, str) or not re.fullmatch(r"task-[0-9a-f]{16}", task_id):
        raise A2AError(-32602, "tasks/get 需要合法的任务 id")
    history_length = params.get("historyLength")
    if history_length is not None and (
        isinstance(history_length, bool)
        or not isinstance(history_length, int)
        or history_length < 0
    ):
        raise A2AError(-32602, "historyLength 必须是非负整数")
    path = _task_path(task_id, data_dir)
    if not path.is_file():
        raise A2AError(-32001, f"任务不存在：{task_id}")
    task = json.loads(path.read_text(encoding="utf-8"))
    if history_length is not None:
        task["history"] = task.get("history", [])[-history_length:] if history_length else []
    emit_protocol(
        protocol="a2a",
        direction="response",
        method="tasks/get",
        task_id=task_id,
        context_id=task.get("contextId"),
        state=(task.get("status") or {}).get("state"),
        history_length=len(task.get("history") or []),
        data_dir=_data_dir(data_dir),
    )
    return task


async def message_send(params: Any, data_dir: str | Path | None = None) -> dict:
    request, task = _submitted_task(params, data_dir)
    working = _working_task(task, data_dir)
    return await _execute_task(request, working, data_dir)


async def message_stream(params: Any,
                         data_dir: str | Path | None = None) -> AsyncIterator[dict]:
    request, task = _submitted_task(params, data_dir)
    yield task
    working = _working_task(task, data_dir)
    yield _status_event(working, final=False)
    final = await _execute_task(request, working, data_dir)
    for artifact in final["artifacts"]:
        yield _artifact_event(final, artifact)
    yield _status_event(final, final=True)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m review_runtime.a2a",
        description="A2A 消息适配：AgentCard、message/send、message/stream、tasks/get",
    )
    parser.add_argument("--card", action="store_true", help="打印 AgentCard JSON")
    parser.add_argument("--url", default="http://localhost:8080/a2a")
    parser.add_argument(
        "--request",
        help="包含 JSON-RPC 请求或 params 的 JSON 文件；省略时读取 stdin",
    )
    parser.add_argument(
        "--method", choices=("message/send", "message/stream", "tasks/get"),
        help="覆盖请求中的 method；缺省取 JSON-RPC method 或 message/send",
    )
    parser.add_argument("--data-dir")
    return parser


def main() -> None:
    args = _parser().parse_args()
    if hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if args.card:
        print(json.dumps(agent_card(args.url), ensure_ascii=False, indent=2))
        return
    raw = Path(args.request).read_text(encoding="utf-8") if args.request else sys.stdin.read()
    payload = json.loads(raw)
    inferred_method = payload.get("method") if isinstance(payload, dict) else None
    method = args.method or inferred_method or "message/send"
    if method not in {"message/send", "message/stream", "tasks/get"}:
        print(json.dumps({
            "jsonrpc": "2.0",
            "error": {"code": -32601, "message": f"未实现的方法 {method!r}"},
        }, ensure_ascii=False, indent=2))
        raise SystemExit(2)
    params = payload.get("params", payload) if isinstance(payload, dict) else payload
    try:
        if method == "message/stream":
            async def emit_stream() -> None:
                async for event in message_stream(params, data_dir=args.data_dir):
                    print(json.dumps(event, ensure_ascii=False), flush=True)

            asyncio.run(emit_stream())
            return
        if method == "tasks/get":
            task = tasks_get(params, data_dir=args.data_dir)
        else:
            task = asyncio.run(message_send(params, data_dir=args.data_dir))
    except A2AError as exc:
        print(json.dumps({
            "jsonrpc": "2.0",
            "error": {"code": exc.code, "message": exc.message},
        }, ensure_ascii=False, indent=2))
        raise SystemExit(2)
    print(json.dumps(task, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
