from __future__ import annotations

import asyncio
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import httpx

from review_runtime.models import Message
from review_runtime.runtime.trace import TraceWriter

RETRY_STATUS = frozenset({429, 500, 502, 503, 504})
RETRY_DELAYS_S = (2.0, 5.0, 10.0)


@dataclass
class LLMResponse:
    content: str | None
    tool_calls: list[dict]
    input_tokens: int
    output_tokens: int


class LLMRequestError(RuntimeError):
    """LLM 调用失败，code 与 runtime/errors.py 的恢复策略对齐。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class LLMClient(Protocol):
    async def generate(self, messages: list[Message],
                       tools: list[dict]) -> LLMResponse: ...


def infer_role(messages: list[Message], tools: list[dict]) -> str:
    """从工具集/系统提示推断当前调用角色，用于按角色回放和审计。

    生成侧不把 role 传给客户端，因此回放侧必须能稳定识别出调用方；
    否则多角色 trace 中同一 step 下不同角色的响应会互相串。
    """
    names = {
        item.get("function", {}).get("name")
        for item in tools
        if isinstance(item, dict)
    }
    if "verify_finding" in names:
        return "verifier"
    if "parse_diff" in names:
        return "orchestrator"
    system = messages[0].content if messages else ""
    for marker, role in (
        ("Bug Hunter", "bug_hunter"),
        ("Security Auditor", "security_auditor"),
        ("Style/Perf Auditor", "style_perf_auditor"),
        ("Test Auditor", "test_auditor"),
        ("Verifier", "verifier"),
        ("编排者", "orchestrator"),
    ):
        if marker in system:
            return role
    if "压缩" in system or "摘要" in system:
        return "summarizer"
    return "unknown"


def _message_payload(message: Message) -> dict[str, Any]:
    payload: dict[str, Any] = {"role": message.role, "content": message.content}
    if message.tool_calls:
        payload["tool_calls"] = [
            {
                "id": call.get("id") or f"call_{index}",
                "type": "function",
                "function": {
                    "name": call["name"],
                    "arguments": json.dumps(
                        call.get("args", {}), ensure_ascii=False, sort_keys=True
                    ),
                },
            }
            for index, call in enumerate(message.tool_calls)
        ]
    if message.tool_call_id:
        payload["tool_call_id"] = message.tool_call_id
    return payload


def _parse_tool_calls(message: dict) -> list[dict]:
    calls: list[dict] = []
    for call in message.get("tool_calls") or []:
        function = call["function"]
        raw_args = function.get("arguments", "{}")
        args = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
        calls.append({
            "id": call.get("id") or f"call_{len(calls)}",
            "name": function["name"],
            "args": args,
        })
    return calls


class OpenAICompatibleClient:
    def __init__(self, model: str | None = None, base_url: str | None = None,
                 api_key: str | None = None) -> None:
        self.model = model or os.getenv("LLM_MODEL", "gpt-4o-mini")
        self.base_url = (
            base_url
            or os.getenv("LLM_BASE_URL")
            or "https://api.openai.com/v1"
        ).rstrip("/")
        self.api_key = api_key if api_key is not None else os.getenv("LLM_API_KEY", "")
        self.timeout_s = float(os.getenv("LLM_TIMEOUT_S", "120"))

    async def generate(self, messages: list[Message],
                       tools: list[dict]) -> LLMResponse:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [_message_payload(message) for message in messages],
        }
        if tools:
            payload["tools"] = tools
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        last_error: Exception | None = None
        for attempt in range(len(RETRY_DELAYS_S) + 1):
            try:
                async with httpx.AsyncClient(
                    timeout=httpx.Timeout(self.timeout_s)
                ) as client:
                    response = await client.post(
                        f"{self.base_url}/chat/completions",
                        json=payload,
                        headers=headers,
                    )
                if response.status_code in RETRY_STATUS:
                    last_error = LLMRequestError(
                        "RATE_LIMIT" if response.status_code == 429 else "INTERNAL",
                        f"LLM 返回 {response.status_code}: "
                        f"{response.text[:300]}",
                    )
                    if attempt < len(RETRY_DELAYS_S):
                        await asyncio.sleep(RETRY_DELAYS_S[attempt])
                        continue
                    raise last_error
                response.raise_for_status()
                data = response.json()
                message = data["choices"][0]["message"]
                usage = data.get("usage", {})
                return LLMResponse(
                    content=message.get("content"),
                    tool_calls=_parse_tool_calls(message),
                    input_tokens=usage.get("prompt_tokens", 0),
                    output_tokens=usage.get("completion_tokens", 0),
                )
            except httpx.TimeoutException as exc:
                last_error = LLMRequestError("TIMEOUT", f"LLM 请求超时：{exc}")
                if attempt < len(RETRY_DELAYS_S):
                    await asyncio.sleep(RETRY_DELAYS_S[attempt])
                    continue
                raise last_error from exc
            except httpx.HTTPStatusError as exc:
                status = exc.response.status_code
                code = (
                    "PERMISSION_DENIED"
                    if status in (401, 403)
                    else "INTERNAL"
                )
                raise LLMRequestError(
                    code,
                    f"LLM 返回 {status}: {exc.response.text[:300]}",
                ) from exc
            except httpx.HTTPError as exc:
                last_error = LLMRequestError(
                    "INTERNAL",
                    f"LLM 网络错误：{type(exc).__name__}: {exc!r}",
                )
                if attempt < len(RETRY_DELAYS_S):
                    await asyncio.sleep(RETRY_DELAYS_S[attempt])
                    continue
                raise last_error from exc
            except (json.JSONDecodeError, KeyError, IndexError, TypeError) as exc:
                raise LLMRequestError(
                    "PARSE_ERROR",
                    f"LLM 响应结构不合法：{type(exc).__name__}: {exc}",
                ) from exc
        raise last_error or LLMRequestError("INTERNAL", "LLM 调用失败")


class ReplayClient:
    def __init__(self, run_id: str = "sample", *,
                 data_dir: str | Path | None = None,
                 trace_dir: str | Path | None = None) -> None:
        self.run_id = run_id
        writer = TraceWriter(data_dir=data_dir, trace_dir=trace_dir)
        self._by_role = writer.responses_by_role(run_id)
        self._positions = {role: 0 for role in self._by_role}

    async def generate(self, messages: list[Message],
                       tools: list[dict]) -> LLMResponse:
        role = infer_role(messages, tools)
        queue_role = role
        queue = self._by_role.get(role)
        if queue is None and len(self._by_role) == 1:
            # 单角色 trace（或测试里直接调用 generate([], [])）无法从提示
            # 推断角色时，回退到唯一队列，保持旧行为。
            queue_role = next(iter(self._by_role))
            queue = self._by_role[queue_role]
        if queue is None:
            available = ", ".join(sorted(self._by_role)) or "（空）"
            raise IndexError(
                f"No recorded LLM response for role={role!r} in run "
                f"{self.run_id!r}; available roles: {available}"
            )
        position = self._positions.get(queue_role, 0)
        if position >= len(queue):
            raise IndexError(
                f"No recorded LLM response for role={queue_role!r} call "
                f"{position} in run {self.run_id!r}"
            )
        self._positions[queue_role] = position + 1
        return queue[position]


def create_client(run_id: str = "sample", *,
                  data_dir: str | Path | None = None,
                  trace_dir: str | Path | None = None) -> LLMClient:
    if os.getenv("LLM_API_KEY", "").strip():
        return OpenAICompatibleClient()
    return ReplayClient(run_id=run_id, data_dir=data_dir, trace_dir=trace_dir)