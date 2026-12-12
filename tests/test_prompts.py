"""真实模型 Orchestrator 指令：与 A 组实际工具集和 verifier 缺失保持一致。"""

from review_runtime.models import Blackboard
from review_runtime.runtime.loop import _initial_messages


def test_instruction_matches_available_tools():
    messages = _initial_messages("--- a/x\n+++ b/x\n", Blackboard(), False)
    instruction = messages[0].content
    assert messages[0].role == "system"
    assert messages[0].pinned
    for token in ("parse_diff", "list_hunks", "dedupe_findings"):
        assert token in instruction
    assert "不要" in instruction and "dedupe_findings（它必然返回 NOT_FOUND）" in instruction
    assert "没有 emit_finding、verify_finding" in instruction


def test_instruction_forbids_self_verdict_without_verifier():
    messages = _initial_messages("--- a/x\n+++ b/x\n", Blackboard(), False)
    instruction = messages[0].content
    assert "verdicts 必须为空数组" in instruction
    assert "禁止自行给出" in instruction


def test_instruction_keeps_schema_and_enums():
    messages = _initial_messages("--- a/x\n+++ b/x\n", Blackboard(), False)
    instruction = messages[0].content
    for token in ("blocker", "major", "minor", "nit",
                  "security", "performance", "style"):
        assert token in instruction
    assert "ReviewReport JSON Schema" in instruction
    assert '"properties"' in instruction
    assert "hunk_id 不是 ref_id" in instruction
    assert "markdown 代码块" in instruction
