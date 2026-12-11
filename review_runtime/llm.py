from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import httpx

from review_runtime.models import Message
from review_runtime.runtime.trace import TraceWriter


@dataclass
class LLMResponse:
    content: str | None
    tool_calls: list[dict]
    input_tokens: int
    output_tokens: int


class LLMClient(Protocol):
    async def generate(self, messages: list[Message],
                       tools: list[dict]) -> LLMResponse: ...


class OpenAICompatibleClient:
    def __init__(self, model: str | None = None, base_url: str | None = None,
                 api_key: str | None = None) -> None:
        self.model = model or os.getenv("LLM_MODEL", "gpt-4o-mini")
        self.base_url = (
            base_url or os.getenv("LLM_BASE_URL", "https://api.openai.com/v1")
        ).rstrip("/")
        self.api_key = api_key if api_key is not None else os.getenv("LLM_API_KEY", "")

    async def generate(self, messages: list[Message],
                       tools: list[dict]) -> LLMResponse:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [
                {"role": message.role, "content": message.content}
                for message in messages
            ],
        }
        if tools:
            payload["tools"] = tools
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        async with httpx.AsyncClient() as client:
            response = await client.post(
                f"{self.base_url}/chat/completions", json=payload, headers=headers
            )
        response.raise_for_status()
        data = response.json()
        message = data["choices"][0]["message"]
        tool_calls = []
        for call in message.get("tool_calls", []):
            function = call["function"]
            raw_args = function.get("arguments", "{}")
            args = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
            tool_calls.append({"name": function["name"], "args": args})
        usage = data.get("usage", {})
        return LLMResponse(
            content=message.get("content"),
            tool_calls=tool_calls,
            input_tokens=usage.get("prompt_tokens", 0),
            output_tokens=usage.get("completion_tokens", 0),
        )


class ReplayClient:
    def __init__(self, run_id: str = "sample", *,
                 data_dir: str | Path | None = None,
                 trace_dir: str | Path | None = None) -> None:
        self.run_id = run_id
        self._responses = TraceWriter(
            data_dir=data_dir, trace_dir=trace_dir
        ).responses(run_id)
        self._position = 0

    async def generate(self, messages: list[Message],
                       tools: list[dict]) -> LLMResponse:
        if self._position >= len(self._responses):
            raise IndexError(
                f"No recorded LLM response for replay call {self._position} "
                f"in run {self.run_id!r}"
            )
        response = self._responses[self._position]
        self._position += 1
        return response


def create_client(run_id: str = "sample", *,
                  data_dir: str | Path | None = None,
                  trace_dir: str | Path | None = None) -> LLMClient:
    if os.getenv("LLM_API_KEY", "").strip():
        return OpenAICompatibleClient()
    return ReplayClient(run_id=run_id, data_dir=data_dir, trace_dir=trace_dir)
