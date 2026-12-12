"""真实模型 Orchestrator 指令：工具顺序、id 约束与 ReviewReport schema 必须写进系统消息。"""

from review_runtime.models import Blackboard
from review_runtime.runtime.loop import _initial_messages


def test_instruction_contains_tool_order_and_id_rules():
    messages = _initial_messages("--- a/x\n+++ b/x\n", Blackboard(), False)
    instruction = messages[0].content
    assert messages[0].role == "system"
    assert messages[0].pinned
    for token in ("parse_diff", "list_hunks", "emit_finding", "finding_id", "禁止"):
        assert token in instruction
    for token in ("blocker", "major", "minor", "nit", "security", "performance", "style"):
        assert token in instruction
    assert "ReviewReport JSON Schema" in instruction


def test_instruction_embeds_report_schema():
    messages = _initial_messages("--- a/x\n+++ b/x\n", Blackboard(), False)
    instruction = messages[0].content
    assert '"properties"' in instruction
    assert "line_start" in instruction
