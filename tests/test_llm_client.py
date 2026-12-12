"""真实模型客户端的超时配置：httpx 默认 5s 读超时不足以支撑推理型模型。"""

from review_runtime.llm import OpenAICompatibleClient, _parse_tool_calls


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


def test_parse_tool_calls_keeps_ids():
    calls = _parse_tool_calls({"tool_calls": [{
        "id": "abc",
        "function": {"name": "list_hunks", "arguments": '{"x": 1}'},
    }]})
    assert calls == [{"id": "abc", "name": "list_hunks", "args": {"x": 1}}]
