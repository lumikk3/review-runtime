"""A2A（Agent2Agent）消息格式适配。

只实现消息格式与一次 `message/send` 的编解码：AgentCard、Message、Task、Artifact。
不包含 HTTP 传输、流式推送和 `tasks/get` 等远端任务管理。
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import review_runtime.tools  # noqa: F401  注册业务工具
from review_runtime.aggregation.report import render_markdown
from review_runtime.config import GROUP_CONFIGS, Config
from review_runtime.llm import create_client
from review_runtime.models import ReviewReport
from review_runtime.runtime.loop import _run_id, run_review
from review_runtime.runtime.trace import TraceWriter

AGENT_NAME = "code-review-runtime"
AGENT_VERSION = "0.1.0"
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
            "streaming": False,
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
    if group is None and isinstance(metadata, dict):
        if isinstance(metadata.get("group"), str):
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
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace(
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


async def message_send(params: Any, data_dir: str | Path | None = None) -> dict:
    if not isinstance(params, dict):
        raise A2AError(-32602, "message/send 的 params 必须是对象")
    request = extract_request(params.get("message"))
    task_id = task_id_for(request["message_id"], request["diff"], request["group"])
    context_id = request["context_id"] or task_id
    history = [params["message"]]

    run_id = _run_id(request["diff"], request["group"])
    trace = TraceWriter(data_dir=data_dir)
    try:
        client = create_client(run_id, data_dir=trace.data_dir)
        config = Config(group=request["group"], dry_run=True)
        report = await run_review(request["diff"], config, client, trace)
    except Exception as exc:  # 失败也要返回 A2A Task，不把异常抛给调用方
        return _task(
            task_id, context_id, "failed", f"评审执行失败：{exc}", [], history,
            {"run_id": run_id, "group": request["group"]},
        )

    text = (
        f"评审结束：stop_reason={report.stop_reason}，"
        f"findings={len(report.findings)}，conflicts={len(report.conflicts)}"
    )
    return _task(
        task_id, context_id, _state_for(report.stop_reason), text,
        _artifacts(task_id, report), history,
        {"run_id": report.run_id, "group": report.group},
    )


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m review_runtime.a2a",
        description="A2A 消息格式适配：打印 AgentCard 或处理一次 message/send",
    )
    parser.add_argument("--card", action="store_true", help="打印 AgentCard JSON")
    parser.add_argument("--url", default="http://localhost:8080/a2a")
    parser.add_argument(
        "--request",
        help="包含 JSON-RPC message/send 请求或 params 的 JSON 文件；省略时读取 stdin",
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
    params = payload.get("params", payload) if isinstance(payload, dict) else payload
    try:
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
