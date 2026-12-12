"""最小 MCP（Model Context Protocol）stdio 服务，把工具注册表暴露给外部 Agent。

协议实现只覆盖本地 stdio 场景需要的子集：initialize、notifications/initialized、
ping、tools/list、tools/call。传输为 JSON-RPC 2.0 换行分帧，不引入第三方依赖。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import review_runtime.tools  # noqa: F401  注册业务工具
from review_runtime.models import Blackboard, RunState
from review_runtime.runtime.errors import error_result
from review_runtime.runtime.store import ContentStore
from review_runtime.runtime.tools import dispatch, schemas_for_role
from review_runtime.tools.diff import ALL_ROLES

SERVER_NAME = "review-runtime"
SERVER_VERSION = "0.1.0"
PROTOCOL_VERSION = "2024-11-05"
SUPPORTED_PROTOCOLS = frozenset({"2024-11-05", "2025-03-26", "2025-06-18"})
WRITE_TOOLS = frozenset({"run_tests", "post_review_comment"})


@dataclass
class Session:
    role: str
    allow_write: bool
    state: RunState
    store: ContentStore
    board: Blackboard = field(default_factory=Blackboard)


def build_session(role: str, allow_write: bool, data_dir: str | Path) -> Session:
    directory = Path(data_dir)
    return Session(
        role=role,
        allow_write=allow_write,
        state=RunState(run_id=f"mcp-{role}", phase="ACT"),
        store=ContentStore(directory / "mcp-content.sqlite3"),
    )


def visible_tools(role: str, allow_write: bool) -> list[dict]:
    tools = []
    for item in schemas_for_role(role):
        function = item["function"]
        if not allow_write and function["name"] in WRITE_TOOLS:
            continue
        tools.append({
            "name": function["name"],
            "description": function["description"],
            "inputSchema": function["parameters"],
        })
    return tools


def _error(request_id: Any, code: int, message: str) -> dict:
    return {
        "jsonrpc": "2.0",
        "id": request_id,
        "error": {"code": code, "message": message},
    }


def _tool_payload(result) -> dict:
    if result.ok:
        return {
            "content": [{"type": "text", "text": result.content or "（空结果）"}],
            "isError": False,
        }
    error = json.dumps(
        {"ok": False, "error": result.error}, ensure_ascii=False, sort_keys=True
    )
    return {"content": [{"type": "text", "text": error}], "isError": True}


async def handle_message(message: Any, session: Session) -> dict | None:
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        request_id = message.get("id") if isinstance(message, dict) else None
        return _error(request_id, -32600, "不是合法的 JSON-RPC 2.0 消息")
    method = message.get("method")
    request_id = message.get("id")
    is_notification = "id" not in message
    params = message.get("params") or {}
    if not isinstance(method, str) or not isinstance(params, dict):
        return _error(request_id, -32600, "缺少 method 或 params 不是对象")

    if method == "initialize":
        requested = params.get("protocolVersion")
        version = requested if requested in SUPPORTED_PROTOCOLS else PROTOCOL_VERSION
        response = {
            "jsonrpc": "2.0",
            "id": request_id,
            "result": {
                "protocolVersion": version,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
            },
        }
    elif method == "ping":
        response = {"jsonrpc": "2.0", "id": request_id, "result": {}}
    elif method == "tools/list":
        response = {
            "jsonrpc": "2.0",
            "id": request_id,
            "result": {"tools": visible_tools(session.role, session.allow_write)},
        }
    elif method == "tools/call":
        name = params.get("name")
        arguments = params.get("arguments", {})
        if not isinstance(name, str) or not isinstance(arguments, dict):
            return _error(request_id, -32602, "tools/call 需要字符串 name 与对象 arguments")
        if name in WRITE_TOOLS and not session.allow_write:
            result = error_result(
                "PERMISSION_DENIED",
                f"写入类工具 {name!r} 需要以 --allow-write 启动 MCP 服务",
                "由操作者确认后重启服务再调用",
            )
        else:
            result = await dispatch(
                session.role, name, arguments, session.state,
                session.board, session.store,
            )
        response = {
            "jsonrpc": "2.0",
            "id": request_id,
            "result": _tool_payload(result),
        }
    else:
        response = _error(request_id, -32601, f"未实现的方法 {method!r}")

    return None if is_notification else response


def _decode(line: str) -> tuple[Any, dict | None]:
    try:
        return json.loads(line), None
    except json.JSONDecodeError as exc:
        return None, _error(None, -32700, f"JSON 解析失败：{exc}")


async def serve(session: Session) -> None:
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue[str | None] = asyncio.Queue()

    def pump() -> None:
        for line in sys.stdin:
            loop.call_soon_threadsafe(queue.put_nowait, line)
        loop.call_soon_threadsafe(queue.put_nowait, None)

    threading.Thread(target=pump, daemon=True).start()

    while True:
        line = await queue.get()
        if line is None:
            return
        if not line.strip():
            continue
        message, parse_error = _decode(line)
        response = parse_error
        if response is None:
            try:
                response = await handle_message(message, session)
            except Exception as exc:  # 协议层兜底，避免单条消息打断服务
                response = _error(None, -32603, f"服务内部错误：{exc}")
        if response is not None:
            sys.stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
            sys.stdout.flush()


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m review_runtime.mcp_server",
        description="以 MCP stdio 服务暴露评审工具注册表",
    )
    parser.add_argument("--role", choices=sorted(ALL_ROLES), default="orchestrator")
    parser.add_argument("--data-dir")
    parser.add_argument(
        "--allow-write", action="store_true",
        help="允许 run_tests 与 post_review_comment（对应 NEEDS_HUMAN 人工确认）",
    )
    return parser


def main() -> None:
    args = _parser().parse_args()
    if hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(encoding="utf-8", errors="replace")
    data_dir = Path(
        args.data_dir or os.getenv("REVIEW_DATA_DIR", "./.review_data")
    )
    session = build_session(args.role, args.allow_write, data_dir)
    asyncio.run(serve(session))


if __name__ == "__main__":
    main()
