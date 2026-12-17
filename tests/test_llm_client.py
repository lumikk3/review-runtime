"""真实模型客户端的超时配置：httpx 默认 5s 读超时不足以支撑推理型模型。"""

import asyncio

import httpx
import pytest

import review_runtime.llm as llm_module
from review_runtime.llm import (
    LLMRequestError,
    LLMResponse,
    OpenAICompatibleClient,
    ReplayClient,
    _parse_tool_calls,
    infer_role,
)
from review_runtime.models import Message
from review_runtime.runtime.trace import TraceWriter


def test_timeout_defaults_to_120_seconds(monkeypatch):
    monkeypatch.delenv("LLM_TIMEOUT_S", raising=False)
    client = OpenAICompatibleClient(api_key="test")
    assert client.timeout_s == 120.0


def test_timeout_follows_env(monkeypatch):
    monkeypatch.setenv("LLM_TIMEOUT_S", "77")
    client = OpenAICompatibleClient(api_key="test")
    assert client.timeout_s == 77.0


def test_null_tool_calls_are_empty():
    assert _parse_tool_calls({"tool_calls": None}) == []
    assert _parse_tool_calls({}) == []


def test_network_error_message_includes_exception_type(monkeypatch):
    class FailingClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, *args, **kwargs):
            raise httpx.ConnectError("")

    monkeypatch.setattr(llm_module, "RETRY_DELAYS_S", (0.0, 0.0))
    monkeypatch.setattr(
        llm_module.httpx, "AsyncClient", lambda **kwargs: FailingClient()
    )
    client = OpenAICompatibleClient(api_key="test")

    with pytest.raises(LLMRequestError) as exc:
        asyncio.run(client.generate([Message("user", "ok", 1, "plan")], []))

    assert "LLM 网络错误" in str(exc.value)
    assert "ConnectError" in str(exc.value)


def test_parse_tool_calls_keeps_ids():
    calls = _parse_tool_calls({"tool_calls": [{
        "id": "abc",
        "function": {"name": "list_hunks", "arguments": '{"x": 1}'},
    }]})
    assert calls == [{"id": "abc", "name": "list_hunks", "args": {"x": 1}}]


def test_infer_role_distinguishes_reviewers_and_summarizer():
    assert infer_role([], [{"function": {"name": "verify_finding"}}]) == "verifier"
    assert infer_role([], [{"function": {"name": "parse_diff"}}]) == "orchestrator"
    assert infer_role(
        [Message("system", "你是 Bug Hunter。", 3, "instruction")], []
    ) == "bug_hunter"
    assert infer_role(
        [Message("system", "你是 Security Auditor。", 3, "instruction")], []
    ) == "security_auditor"
    assert infer_role(
        [Message("system", "你是 Style/Perf Auditor。", 3, "instruction")], []
    ) == "style_perf_auditor"
    assert infer_role(
        [Message("system", "将输入压缩为结构化中文摘要。", 3, "instruction")], []
    ) == "summarizer"


def test_replay_client_consumes_each_role_queue_independently(tmp_path):
    writer = TraceWriter(data_dir=tmp_path)
    for step, role, content in [
        (1, "orchestrator", "o1"),
        (1, "bug_hunter", "b1"),
        (1, "security_auditor", "s1"),
        (2, "bug_hunter", "b2"),
        (2, "security_auditor", "s2"),
    ]:
        writer.record_response(
            "run", step, role, LLMResponse(content, [], 1, 1)
        )

    replay = ReplayClient("run", data_dir=tmp_path)
    orchestrator_tools = [{"function": {"name": "parse_diff"}}]
    reviewer_tools = [{"function": {"name": "list_hunks"}}]
    orchestrator = [Message("system", "完成代码评审", 5, "instruction")]
    bug = [Message("system", "你是 Bug Hunter。", 5, "instruction")]

    assert asyncio.run(replay.generate(orchestrator, orchestrator_tools)).content == "o1"
    assert asyncio.run(replay.generate(bug, reviewer_tools)).content == "b1"
    assert asyncio.run(replay.generate(bug, reviewer_tools)).content == "b2"
