"""MCP（Model Context Protocol）服务，把工具注册表暴露给外部 Agent。

协议实现覆盖 initialize、notifications/initialized、ping、tools/list、tools/call。
支持 JSON-RPC 2.0 换行分帧 stdio 与 HTTP/SSE 传输，不引入第三方依赖。
"""

from __future__ import annotations

import argparse
import asyncio
import hmac
import json
import os
import queue
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import review_runtime.tools  # noqa: F401  注册业务工具
from review_runtime import __version__
from review_runtime.models import Blackboard, RunState
from review_runtime.runtime.errors import error_result
from review_runtime.runtime.observability import emit_protocol, set_run_context
from review_runtime.runtime.store import ContentStore
from review_runtime.runtime.tools import dispatch, schemas_for_role
from review_runtime.tools.diff import ALL_ROLES

SERVER_NAME = "review-runtime"
SERVER_VERSION = __version__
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
    data_dir: Path | None = None


def build_session(role: str, allow_write: bool, data_dir: str | Path) -> Session:
    directory = Path(data_dir)
    return Session(
        role=role,
        allow_write=allow_write,
        state=RunState(run_id=f"mcp-{role}", phase="ACT"),
        store=ContentStore(directory / "mcp-content.sqlite3"),
        data_dir=directory,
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
    """协议录制外壳：记录每个 JSON-RPC 请求/响应，再交给实际分发。"""
    started = time.perf_counter()
    if session.data_dir is not None:
        set_run_context(session.state.run_id, session.data_dir)

    method = message.get("method") if isinstance(message, dict) else None
    request_id = message.get("id") if isinstance(message, dict) else None
    params = message.get("params") if isinstance(message, dict) else None
    tool_name = params.get("name") if isinstance(params, dict) else None

    try:
        response = await _handle_message_inner(message, session)
    except Exception as exc:
        emit_protocol(
            protocol="mcp", direction="response", method=method,
            request_id=request_id, tool=tool_name, role=session.role,
            allow_write=session.allow_write, error_code="INTERNAL",
            error=str(exc)[:1000],
            latency_ms=round((time.perf_counter() - started) * 1000, 2),
            data_dir=session.data_dir,
        )
        raise

    error = (response or {}).get("error") if isinstance(response, dict) else None
    result = (response or {}).get("result") if isinstance(response, dict) else None
    emit_protocol(
        protocol="mcp",
        direction="notification" if response is None else "response",
        method=method,
        request_id=request_id,
        tool=tool_name,
        role=session.role,
        allow_write=session.allow_write,
        is_error=bool(error) or (
            isinstance(result, dict) and result.get("isError")
        ),
        error_code=(error or {}).get("code") if isinstance(error, dict) else None,
        error_message=(error or {}).get("message") if isinstance(error, dict) else None,
        request=params,
        response=result if method != "tools/list" else {
            "tools": [t.get("name") for t in (result or {}).get("tools", [])]
        },
        latency_ms=round((time.perf_counter() - started) * 1000, 2),
        data_dir=session.data_dir,
    )
    return response


async def _handle_message_inner(message: Any, session: Session) -> dict | None:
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


@dataclass
class _SSEClient:
    session: Session
    messages: queue.Queue[dict | None] = field(default_factory=queue.Queue)
    call_lock: threading.Lock = field(default_factory=threading.Lock)


class _MCPHTTPServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address: tuple[str, int], role: str, allow_write: bool,
                 data_dir: Path, token: str | None = None) -> None:
        self.role = role
        self.allow_write = allow_write
        self.data_dir = data_dir
        self.token = token
        self.clients: dict[str, _SSEClient] = {}
        self.clients_lock = threading.Lock()
        super().__init__(address, _MCPHTTPHandler)

    def register_client(self) -> tuple[str, _SSEClient]:
        session_id = uuid.uuid4().hex
        client = _SSEClient(build_session(
            self.role, self.allow_write, self.data_dir / "sessions" / session_id
        ))
        with self.clients_lock:
            self.clients[session_id] = client
        return session_id, client

    def get_client(self, session_id: str) -> _SSEClient | None:
        with self.clients_lock:
            return self.clients.get(session_id)

    def remove_client(self, session_id: str) -> None:
        with self.clients_lock:
            self.clients.pop(session_id, None)

    def server_close(self) -> None:
        with self.clients_lock:
            clients = list(self.clients.values())
            self.clients.clear()
        for client in clients:
            client.messages.put(None)
        super().server_close()


class _MCPHTTPHandler(BaseHTTPRequestHandler):
    server: _MCPHTTPServer
    protocol_version = "HTTP/1.1"

    def _send_json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_event(self, event: str, data: str) -> None:
        self.wfile.write(
            f"event: {event}\ndata: {data}\n\n".encode()
        )
        self.wfile.flush()

    def _authorized(self) -> bool:
        token = self.server.token
        if not token:
            return True
        header = self.headers.get("Authorization", "")
        if not hmac.compare_digest(header, f"Bearer {token}"):
            self._send_json(
                401, {"error": "需要 Authorization: Bearer <token>"}
            )
            return False
        return True

    def do_GET(self) -> None:
        if not self._authorized():
            return
        if urlsplit(self.path).path.rstrip("/") != "/sse":
            self._send_json(404, {"error": "仅提供 GET /sse"})
            return
        session_id, client = self.server.register_client()
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self.end_headers()
            self._send_event("endpoint", f"/messages/?session_id={session_id}")
            while True:
                response = client.messages.get()
                if response is None:
                    break
                self._send_event(
                    "message", json.dumps(response, ensure_ascii=False)
                )
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            self.server.remove_client(session_id)

    def do_POST(self) -> None:
        if not self._authorized():
            return
        parsed = urlsplit(self.path)
        if parsed.path.rstrip("/") != "/messages":
            self._send_json(404, {"error": "仅提供 POST /messages"})
            return
        session_ids = parse_qs(parsed.query).get("session_id", [])
        client = self.server.get_client(session_ids[0]) if len(session_ids) == 1 else None
        if client is None:
            self._send_json(404, {"error": "未知或已断开的 MCP SSE 会话"})
            return
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            length = -1
        if length < 0:
            self._send_json(411, {"error": "需要合法的 Content-Length"})
            return
        if length > 10 * 1024 * 1024:
            self._send_json(413, {"error": "请求体超过 10 MiB 限制"})
            return
        try:
            payload = json.loads(self.rfile.read(length))
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            self._send_json(400, _error(None, -32700, f"JSON 解析失败：{exc}"))
            return

        with client.call_lock:
            try:
                response = asyncio.run(handle_message(payload, client.session))
            except Exception as exc:  # 与 stdio 一致，单条请求不能打断服务
                request_id = payload.get("id") if isinstance(payload, dict) else None
                response = _error(request_id, -32603, f"服务内部错误：{exc}")
        if response is not None:
            client.messages.put(response)
        self.send_response(202)
        self.send_header("Content-Length", "0")
        self.end_headers()


def create_http_server(host: str, port: int, role: str, allow_write: bool,
                       data_dir: str | Path,
                       token: str | None = None) -> _MCPHTTPServer:
    return _MCPHTTPServer(
        (host, port), role, allow_write, Path(data_dir), token
    )


def serve_http(role: str, allow_write: bool, data_dir: str | Path,
               host: str = "127.0.0.1", port: int = 8000,
               token: str | None = None) -> None:
    server = create_http_server(host, port, role, allow_write, data_dir, token)
    if host not in {"127.0.0.1", "::1", "localhost"} and not token:
        print(
            "警告：非回环地址且未设置 --token；远程部署请自行提供 TLS 与认证。",
            file=sys.stderr, flush=True,
        )
    print(
        f"MCP HTTP/SSE  listening on http://{host}:{server.server_port}/sse",
        file=sys.stderr, flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m review_runtime.mcp_server",
        description="以 MCP stdio 或 HTTP/SSE 服务暴露评审工具注册表",
    )
    parser.add_argument("--role", choices=sorted(ALL_ROLES), default="orchestrator")
    parser.add_argument("--data-dir")
    parser.add_argument(
        "--transport", choices=("stdio", "sse"), default="stdio",
        help="传输方式：换行分帧 stdio（默认）或 HTTP/SSE",
    )
    parser.add_argument("--host", default="127.0.0.1", help="HTTP/SSE 监听地址")
    parser.add_argument("--port", type=int, default=8000, help="HTTP/SSE 监听端口")
    parser.add_argument(
        "--allow-write", action="store_true",
        help="允许 run_tests 与 post_review_comment（对应 NEEDS_HUMAN 人工确认）",
    )
    parser.add_argument(
        "--token",
        help="HTTP/SSE 访问令牌（也可用 REVIEW_MCP_TOKEN）；启用后要求 "
             "Authorization: Bearer <token>",
    )
    return parser


def main() -> None:
    args = _parser().parse_args()
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    data_dir = Path(
        args.data_dir or os.getenv("REVIEW_DATA_DIR", "./.review_data")
    )
    if args.transport == "sse":
        token = args.token or os.getenv("REVIEW_MCP_TOKEN") or None
        serve_http(args.role, args.allow_write, data_dir, args.host, args.port,
                   token)
        return
    session = build_session(args.role, args.allow_write, data_dir)
    asyncio.run(serve(session))


if __name__ == "__main__":
    main()
