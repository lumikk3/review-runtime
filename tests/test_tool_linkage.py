"""严格 OpenAI 兼容端点的 tool 消息协议：assistant 带 tool_calls，tool 带 tool_call_id。"""

import json

from review_runtime.llm import _message_payload
from review_runtime.models import Message, ToolResult
from review_runtime.runtime.loop import _append_tool_message


def test_assistant_message_serializes_tool_calls():
    message = Message(
        "assistant", "", 0, "plan",
        tool_calls=[{"id": "call_1", "name": "parse_diff", "args": {"diff_path": "a.diff"}}],
    )
    payload = _message_payload(message)
    call = payload["tool_calls"][0]
    assert call["id"] == "call_1"
    assert call["type"] == "function"
    assert call["function"]["name"] == "parse_diff"
    assert json.loads(call["function"]["arguments"]) == {"diff_path": "a.diff"}


def test_tool_message_serializes_tool_call_id():
    payload = _message_payload(
        Message("tool", "{}", 1, "observation", tool_call_id="call_1")
    )
    assert payload["tool_call_id"] == "call_1"


def test_plain_message_has_no_tool_fields():
    payload = _message_payload(Message("user", "hi", 1, "goal"))
    assert set(payload) == {"role", "content"}


def test_missing_call_id_falls_back_to_index():
    payload = _message_payload(Message(
        "assistant", "", 0, "plan",
        tool_calls=[{"name": "list_hunks", "args": {}}],
    ))
    assert payload["tool_calls"][0]["id"] == "call_0"


def test_append_tool_message_carries_call_id():
    messages: list[Message] = []
    _append_tool_message(messages, ToolResult(ok=True, content="{}"), 3, "call_9")
    assert messages[-1].role == "tool"
    assert messages[-1].tool_call_id == "call_9"
