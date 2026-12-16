"""审计与上下文事件的只追加存储。

- audit.jsonl：工具分发、权限、幂等、发布等“谁被允许做什么”的记录；
- context.jsonl：摘要、裁剪、换出等上下文管理动作。

与 trace 的区别：trace 面向调试和状态重建；审计面向追责与合规，
因此独立文件、只追加、写入失败不影响主评审链路。
"""

from __future__ import annotations

import contextvars
import json
import os
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

_run_id: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "rr_audit_run_id", default=None
)
_data_dir: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "rr_audit_data_dir", default=None
)
_sinks: dict[str, JsonlSink] = {}
_sinks_lock = threading.Lock()


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


class JsonlSink:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def emit(self, record: dict[str, Any]) -> None:
        line = json.dumps(record, ensure_ascii=False, sort_keys=True, default=str)
        with self._lock, self.path.open("a", encoding="utf-8", newline="\n") as stream:
            stream.write(line + "\n")


def _resolve_dir(explicit: str | Path | None = None) -> Path | None:
    directory = explicit or _data_dir.get() or os.getenv("REVIEW_DATA_DIR")
    if not directory:
        # 未绑定数据目录时保持 no-op，避免单测污染仓库工作目录
        return None
    return Path(directory)


def _sink(kind: str, directory: str | Path | None = None) -> JsonlSink | None:
    resolved = _resolve_dir(directory)
    if resolved is None:
        return None
    path = (resolved / f"{kind}.jsonl").resolve()
    key = str(path)
    with _sinks_lock:
        sink = _sinks.get(key)
        if sink is None:
            sink = JsonlSink(path)
            _sinks[key] = sink
        return sink


_SECRET_MARKERS = ("KEY", "TOKEN", "SECRET", "PASSWORD")


def _secret_values() -> list[str]:
    values = []
    for name, value in os.environ.items():
        if not value or len(value) < 8:
            continue
        if any(marker in name.upper() for marker in _SECRET_MARKERS):
            values.append(value)
    return sorted(set(values), key=len, reverse=True)


def _redact(value: Any) -> Any:
    if isinstance(value, str):
        for secret in _secret_values():
            if secret in value:
                value = value.replace(secret, "***")
        return value
    if isinstance(value, dict):
        return {k: _redact(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_redact(v) for v in value]
    return value


def _shrink(value: Any, max_chars: int = 6000) -> Any:
    """递归裁剪超长字符串并脱敏，避免 diff/报告把协议日志撑得过大。"""
    value = _redact(value)
    if isinstance(value, str):
        if len(value) <= max_chars:
            return value
        return value[:max_chars] + f"…[截断，共 {len(value)} 字符]"
    if isinstance(value, dict):
        return {k: _shrink(v, max_chars) for k, v in list(value.items())[:60]}
    if isinstance(value, list):
        return [_shrink(v, max_chars) for v in value[:60]]
    return value


def emit_audit(**fields: Any) -> None:
    """写入一条审计事件；任何异常都不应阻断评审主流程。"""
    try:
        sink = _sink("audit", fields.pop("data_dir", None))
        if sink is None:
            return
        fields.setdefault("ts", _now())
        fields.setdefault("run_id", _run_id.get())
        fields.setdefault("channel", "audit")
        sink.emit(_shrink(fields))
    except Exception:
        pass


def emit_context(**fields: Any) -> None:
    """写入一条上下文管理事件。"""
    try:
        sink = _sink("context", fields.pop("data_dir", None))
        if sink is None:
            return
        fields.setdefault("ts", _now())
        fields.setdefault("run_id", _run_id.get())
        fields.setdefault("channel", "context_budget")
        sink.emit(_shrink(fields))
    except Exception:
        pass


def emit_protocol(**fields: Any) -> None:
    """写入一条 MCP/A2A 协议事件（JSON-RPC 报文摘要与任务状态）。"""
    try:
        sink = _sink("protocol", fields.pop("data_dir", None))
        if sink is None:
            return
        fields.setdefault("ts", _now())
        fields.setdefault("run_id", _run_id.get())
        fields.setdefault("channel", "protocol")
        sink.emit(_shrink(fields))
    except Exception:
        pass


@contextmanager
def bind_run(run_id: str, data_dir: str | Path) -> Iterator[None]:
    """在一次评审运行期间绑定 run_id 与产物目录。"""
    run_token = _run_id.set(run_id)
    dir_token = _data_dir.set(str(data_dir))
    try:
        yield
    finally:
        _data_dir.reset(dir_token)
        _run_id.reset(run_token)


def set_run_context(run_id: str, data_dir: str | Path) -> None:
    """在长生命周期的 run_review 入口绑定；asyncio Task 间上下文隔离。"""
    _run_id.set(run_id)
    _data_dir.set(str(data_dir))
