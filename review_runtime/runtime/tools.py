from __future__ import annotations

import asyncio
import hashlib
import json
import time
from collections.abc import Callable
from dataclasses import asdict, is_dataclass
from typing import Any

from pydantic import BaseModel, ValidationError

from review_runtime.config import MAX_RESULT_CHARS, RESULT_TRUNCATE_TOKENS
from review_runtime.models import Blackboard, RunState, ToolResult, ToolSpec
from review_runtime.runtime.context import count_tokens
from review_runtime.runtime.errors import error_result
from review_runtime.runtime.observability import emit_audit
from review_runtime.runtime.store import ContentStore

REGISTRY: dict[str, tuple[ToolSpec, Callable]] = {}


def register(spec: ToolSpec, fn: Callable) -> None:
    REGISTRY[spec.name] = (spec, fn)


def board_fingerprint(board: Blackboard) -> str:
    """摘要当前黑板状态，供幂等缓存区分「同一次运行的不同阶段」。

    幂等缓存只按工具名 + 参数做键时，``list_hunks``（参数为空）会在同一个
    数据目录的第二次评审里直接命中上一次的 hunk；``emit_finding`` /
    ``verify_finding`` 还会因为命中缓存而跳过写黑板。把 run_id 与黑板指纹
    一起纳入键，跨 run、跨 diff、同一 session 换 diff 都不会再串数据。
    """
    diff_ref = ""
    for decision in reversed(board.decisions):
        if decision.startswith("original_diff_ref:"):
            diff_ref = decision[len("original_diff_ref:"):]
            break
    payload = {
        "diff": diff_ref,
        "hunks": [
            [hunk.hunk_id, hunk.file, hunk.line_start, hunk.line_end,
             hunk.added, hunk.removed, hunk.context]
            for hunk in board.hunks
        ],
        "findings": [finding.model_dump(mode="json")
                     for finding in board.findings],
        "verdicts": [verdict.model_dump(mode="json")
                     for verdict in board.verdicts],
    }
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()[:16]


def schemas_for_role(role: str) -> list[dict]:
    return [
        {
            "type": "function",
            "function": {
                "name": spec.name,
                "description": spec.description,
                "parameters": spec.params.model_json_schema(),
            },
        }
        for spec, _ in REGISTRY.values()
        if role in spec.allowed_roles
    ]


def _json_default(value: Any) -> Any:
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    if is_dataclass(value) and not isinstance(value, type):
        return asdict(value)
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


def pack_result(raw: Any, store: ContentStore) -> ToolResult:
    if isinstance(raw, ToolResult) and not raw.ok:
        return raw
    if isinstance(raw, ToolResult):
        content = raw.content
        error = raw.error
    elif isinstance(raw, str):
        content = raw
        error = None
    else:
        content = json.dumps(
            raw, ensure_ascii=False, sort_keys=True, default=_json_default
        )
        error = None

    full_size = len(content)
    window = content[:MAX_RESULT_CHARS]
    if full_size <= MAX_RESULT_CHARS and count_tokens(window) <= RESULT_TRUNCATE_TOKENS:
        return ToolResult(ok=True, content=content, full_size=full_size, error=error)

    ref_id = store.put(content)
    suffix = f"\n完整内容 {full_size} 字符，可用 fetch_original 查看（ref_id={ref_id}）"
    token_limit = RESULT_TRUNCATE_TOKENS - count_tokens(suffix)
    low = 0
    high = len(window)
    while low < high:
        middle = (low + high + 1) // 2
        if count_tokens(window[:middle]) <= token_limit:
            low = middle
        else:
            high = middle - 1
    return ToolResult(
        ok=True,
        content=window[:low] + suffix,
        truncated=True,
        full_size=full_size,
        ref_id=ref_id,
        error=error,
    )


async def dispatch(role: str, name: str, args: dict, state: RunState,
                   board: Blackboard, store: ContentStore) -> ToolResult:
    started = time.perf_counter()
    args_hash = hashlib.sha256(
        json.dumps(args or {}, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()[:16]

    def audit(decision: str, **fields: Any) -> None:
        emit_audit(
            action="tool_dispatch",
            decision=decision,
            role=role,
            tool=name,
            step=getattr(state, "step", None),
            args_hash=args_hash,
            latency_ms=round((time.perf_counter() - started) * 1000, 2),
            **fields,
        )

    if name not in REGISTRY:
        audit("denied", reason="not_registered", error_code="NOT_FOUND")
        return error_result(
            "NOT_FOUND", f"工具 {name!r} 未注册", "先查看当前角色可用的工具列表"
        )
    spec, fn = REGISTRY[name]
    if role not in spec.allowed_roles:
        audit("denied", reason="role_not_allowed", error_code="PERMISSION_DENIED",
              allowed_roles=sorted(spec.allowed_roles))
        return error_result(
            "PERMISSION_DENIED",
            f"角色 {role!r} 无权调用工具 {name!r}",
            "只调用当前角色允许的工具",
        )
    state.actor_role = role
    try:
        params = spec.params(**args)
    except ValidationError as exc:
        audit("invalid_args", error_code="INVALID_ARG", detail=str(exc)[:1000])
        return error_result(
            "INVALID_ARG", str(exc), "按工具 JSON Schema 修正参数后重试"
        )

    op_id = hashlib.sha256(
        f"{state.run_id}:{board_fingerprint(board)}:"
        f"{name}:{json.dumps(args, sort_keys=True, default=str)}".encode()
    ).hexdigest()[:16]
    if spec.idempotent:
        cached = store.get_applied_op(op_id)
        if cached is not None:
            audit("idempotent_hit", op_id=op_id,
                  error_code=cached.error.get("code") if cached.error else None)
            return cached

    try:
        raw = await asyncio.wait_for(
            fn(state=state, board=board, store=store, **params.model_dump()),
            timeout=spec.timeout_s,
        )
    except TimeoutError:
        audit("error", reason="timeout", error_code="TIMEOUT", op_id=op_id)
        return error_result(
            "TIMEOUT",
            f"工具 {name!r} 超过 {spec.timeout_s}s 未返回",
            "按恢复策略退避后重试",
        )
    except Exception as exc:  # 工具内部异常也收敛为结构化错误
        audit("error", reason="exception", error_code="INTERNAL", op_id=op_id,
              detail=f"{type(exc).__name__}: {exc}"[:1000])
        return error_result(
            "INTERNAL",
            f"工具 {name!r} 执行失败：{type(exc).__name__}: {exc}",
            "检查工具输入与运行环境后重试；该错误不会自动重试",
        )
    result = pack_result(raw, store)
    if spec.idempotent and result.ok:
        store.put_applied_op(op_id, result)
    audit(
        "executed" if result.ok else "error",
        op_id=op_id,
        idempotent=spec.idempotent,
        error_code=result.error.get("code") if result.error else None,
        result_size=result.full_size or len(result.content or ""),
        truncated=result.truncated,
        ref_id=result.ref_id,
    )
    return result
