import hashlib
import inspect
import json
from pathlib import Path

import pytest
from pydantic import BaseModel, ConfigDict

import review_runtime.tools  # noqa: F401
from review_runtime.config import BACKOFF_S, Config
from review_runtime.llm import LLMResponse
from review_runtime.models import (
    Blackboard,
    ReviewReport,
    RunState,
    ToolSpec,
)
from review_runtime.runtime.errors import error_result
from review_runtime.runtime.loop import (
    _recovery_attempts,
    _run_id,
    _run_review_impl,
    action_signature,
    check_termination,
    pending_confirmation,
    run_review,
)
from review_runtime.runtime.tools import REGISTRY, register
from review_runtime.runtime.trace import TraceWriter

FIXTURE = Path("review_runtime/evals/fixtures/minimal.diff")


class SequenceClient:
    def __init__(self, responses):
        self.responses = responses
        self.calls = 0
        self.messages = []

    async def generate(self, messages, tools):
        self.messages.append(list(messages))
        response = self.responses[self.calls]
        self.calls += 1
        return response


def final_response(diff):
    report = ReviewReport(
        run_id=_run_id(diff),
        group="A",
        findings=[],
        verdicts=[],
        conflicts=[],
        stop_reason="completed",
        metrics={},
    )
    return LLMResponse(report.model_dump_json(), [], 2, 3)


def tool_response(name, args):
    return LLMResponse(None, [{"name": name, "args": args}], 2, 3)


def test_action_signature_is_stable_sha256() -> None:
    args = {"b": 2, "a": 1}
    expected = hashlib.sha256(
        b'list_hunks:{"a": 1, "b": 2}'
    ).hexdigest()[:16]
    assert action_signature("list_hunks", args) == expected
    assert action_signature("list_hunks", {"a": 1, "b": 2}) == expected


def test_check_termination_all_five_reasons_in_priority_order() -> None:
    state = RunState(run_id="terminate", phase="OBSERVE")
    board = Blackboard(decisions=["review_report:{}"])
    assert check_termination(state, board) == "completed"

    board.decisions.append('pending_tool:{"name":"list_hunks","args":{}}')
    board.decisions.append('last_error:{"retryable": false}')
    state.recent_actions = ["same"] * 3
    state.used_tokens = state.token_budget
    state.step = state.max_steps
    assert check_termination(state, board) == "blocked"

    board.decisions = [
        decision for decision in board.decisions
        if not decision.startswith("last_error:")
    ]
    assert check_termination(state, board) == "stuck"

    state.recent_actions = ["one", "two", "three"]
    assert check_termination(state, board) == "budget_exceeded"

    state.used_tokens = 0
    assert check_termination(state, board) == "max_steps"


def test_check_termination_detects_overflow_and_consecutive_failures() -> None:
    state = RunState(run_id="terminate", phase="OBSERVE", consecutive_failures=3)
    board = Blackboard()
    assert check_termination(state, board) == "stuck"

    state.consecutive_failures = 0
    board.decisions.append("budget_level:overflow")
    assert check_termination(state, board) == "budget_exceeded"


async def test_repeated_tool_call_stops_after_exactly_three_signatures(tmp_path) -> None:
    diff = FIXTURE.read_text(encoding="utf-8")
    trace = TraceWriter(data_dir=tmp_path)
    client = SequenceClient([
        tool_response("list_hunks", {}),
        tool_response("list_hunks", {}),
        tool_response("list_hunks", {}),
    ])

    report = await run_review(diff, Config(), client, trace)
    state, _ = trace.resume(report.run_id)

    assert report.stop_reason == "stuck"
    assert client.calls == 3
    assert state.step == 3
    assert len(state.recent_actions) == 3
    assert len(set(state.recent_actions)) == 1
    assert [event.step for event in trace.events(report.run_id)] == [1, 2, 3]


async def test_blocked_error_has_zero_retries(tmp_path) -> None:
    diff = FIXTURE.read_text(encoding="utf-8")
    trace = TraceWriter(data_dir=tmp_path)
    client = SequenceClient([tool_response("test_blocked", {})])
    calls = []

    class EmptyParams(BaseModel):
        model_config = ConfigDict(extra="forbid")

    async def blocked(state, board, store):
        calls.append(state.step)
        return error_result("PERMISSION_DENIED", "injected denial", "人工处理")

    register(ToolSpec(
        "test_blocked", "test only", EmptyParams, "destructive", True,
        frozenset({"orchestrator"}),
    ), blocked)
    try:
        report = await run_review(diff, Config(), client, trace)
        _, board = trace.resume(report.run_id)
        signature = action_signature("test_blocked", {})
        assert report.stop_reason == "blocked"
        assert calls == [1]
        assert client.calls == 1
        assert _recovery_attempts(board, signature, "PERMISSION_DENIED") == 0
    finally:
        REGISTRY.pop("test_blocked", None)


async def test_feed_back_returns_validation_error_then_accepts_repair(tmp_path) -> None:
    diff = FIXTURE.read_text(encoding="utf-8")
    trace = TraceWriter(data_dir=tmp_path)
    client = SequenceClient([
        tool_response("test_echo", {"value": "bad"}),
        tool_response("test_echo", {"value": 1}),
        final_response(diff),
    ])
    calls = []

    class EchoParams(BaseModel):
        model_config = ConfigDict(extra="forbid")
        value: int

    async def echo(state, board, store, value):
        calls.append(value)
        return {"value": value}

    register(ToolSpec(
        "test_echo", "test only", EchoParams, "read", True,
        frozenset({"orchestrator"}),
    ), echo)
    try:
        report = await run_review(diff, Config(), client, trace)
        assert report.stop_reason == "completed"
        assert calls == [1]
        assert client.calls == 3
        feedback = [
            message for message in client.messages[1] if message.role == "tool"
        ]
        assert len(feedback) == 1
        payload = json.loads(feedback[0].content)
        assert payload["error"]["code"] == "INVALID_ARG"
        assert "Input should be a valid integer" in payload["error"]["message"]
    finally:
        REGISTRY.pop("test_echo", None)


async def test_backoff_uses_three_delays_then_marks_tool_degraded(
    tmp_path, monkeypatch
) -> None:
    diff = FIXTURE.read_text(encoding="utf-8")
    trace = TraceWriter(data_dir=tmp_path)
    client = SequenceClient([
        tool_response("test_backoff", {}), final_response(diff)
    ])
    calls = []
    sleeps = []

    class EmptyParams(BaseModel):
        model_config = ConfigDict(extra="forbid")

    async def timeout(state, board, store):
        calls.append(state.step)
        return error_result("TIMEOUT", "injected timeout", "退避后重试")

    async def fake_sleep(delay):
        sleeps.append(delay)

    monkeypatch.setattr("review_runtime.runtime.loop.asyncio.sleep", fake_sleep)
    register(ToolSpec(
        "test_backoff", "test only", EmptyParams, "read", True,
        frozenset({"orchestrator"}),
    ), timeout)
    try:
        report = await run_review(diff, Config(), client, trace)
        _, board = trace.resume(report.run_id)
        signature = action_signature("test_backoff", {})
        assert report.stop_reason == "completed"
        assert calls == [1, 1, 1, 1]
        assert sleeps == list(BACKOFF_S)
        assert _recovery_attempts(board, signature, "TIMEOUT") == 3
        assert "degraded:test_backoff" in board.decisions
    finally:
        REGISTRY.pop("test_backoff", None)


async def test_parse_error_reasks_once_then_uses_parse_fallback(tmp_path) -> None:
    diff = FIXTURE.read_text(encoding="utf-8")
    trace = TraceWriter(data_dir=tmp_path)
    client = SequenceClient([
        LLMResponse("{bad json", [], 0, 0),
        LLMResponse('{"run_id":', [], 0, 0),
    ])

    report = await run_review(diff, Config(), client, trace)
    state, board = trace.resume(report.run_id)

    assert report.stop_reason == "completed"
    assert client.calls == 2
    assert "parse_fallback" in board.decisions
    assert "degraded:llm_response" in board.decisions
    assert state.consecutive_failures == 0
    repair_messages = [
        message for message in client.messages[1] if message.role == "user"
    ]
    assert len(repair_messages) == 2
    repair = repair_messages[-1]
    assert repair.tool_call_id is None
    assert '"code": "PARSE_ERROR"' in repair.content
    assert not any(message.role == "tool" for message in client.messages[1])


async def test_overflow_emits_trace_and_exceeds_budget(tmp_path) -> None:
    diff = FIXTURE.read_text(encoding="utf-8")
    trace = TraceWriter(data_dir=tmp_path)
    client = SequenceClient([tool_response("list_hunks", {})])

    report = await run_review(diff, Config(token_budget=100), client, trace)
    event = trace.events(report.run_id)[-1]
    state, board = trace.resume(report.run_id)

    assert report.stop_reason == "budget_exceeded"
    assert event.budget_level == "overflow"
    assert event.error_code == "context_overflow"
    assert event.context_watermark >= 1.0
    assert state.context_peak >= 100
    assert "budget_level:overflow" in board.decisions


async def test_max_steps_stops_and_second_run_resumes_without_new_llm_call(tmp_path) -> None:
    diff = FIXTURE.read_text(encoding="utf-8")
    trace = TraceWriter(data_dir=tmp_path)
    client = SequenceClient([tool_response("list_hunks", {})])

    report = await run_review(diff, Config(max_steps=1), client, trace)
    resumed_client = SequenceClient([])
    resumed = await run_review(diff, Config(max_steps=1), resumed_client, trace)
    state, _ = trace.resume(report.run_id)

    assert report.stop_reason == "max_steps"
    assert resumed.stop_reason == "max_steps"
    assert resumed_client.calls == 0
    assert state.step == 1
    assert state.phase == "FAILED"


@pytest.mark.parametrize("tool_name,args", [
    ("post_review_comment", {"run_id": "gate-test"}),
    ("run_tests", {"test_path": "tests/test_generated.py"}),
])
async def test_destructive_tools_pause_then_resume_after_confirmation(
    tmp_path, tool_name, args
) -> None:
    diff = FIXTURE.read_text(encoding="utf-8")
    trace = TraceWriter(data_dir=tmp_path)
    client = SequenceClient([tool_response(tool_name, args), final_response(diff)])
    original = REGISTRY[tool_name]
    calls = []

    async def gated(state, board, store, **kwargs):
        calls.append(kwargs)
        return {"executed": True, "dry_run": True}

    REGISTRY[tool_name] = (original[0], gated)
    try:
        paused = await run_review(diff, Config(), client, trace)
        paused_state, paused_board = trace.resume(paused.run_id)
        assert paused.stop_reason == "needs_human"
        assert paused_state.phase == "NEEDS_HUMAN"
        assert paused_state.stop_reason is None
        assert calls == []
        assert any(
            decision.startswith("pending_tool:") for decision in paused_board.decisions
        )
        request = pending_confirmation(paused_board)
        assert request is not None
        assert request["tool"] == tool_name
        assert len(request["confirmation_id"]) == 16

        # 重跑但不出示令牌：必须保持挂起，不能把「重跑」当成确认。
        still_paused = await run_review(diff, Config(), client, trace)
        assert still_paused.stop_reason == "needs_human"
        assert calls == []
        assert client.calls == 1

        report = await run_review(
            diff, Config(), client, trace,
            confirm=request["confirmation_id"],
        )
        state, _ = trace.resume(report.run_id)
        assert report.stop_reason == "completed"
        expected_args = dict(args)
        if tool_name == "post_review_comment":
            expected_args["dry_run"] = True
        assert calls == [expected_args]
        assert state.phase == "DONE"
        assert client.calls == 2
    finally:
        REGISTRY[tool_name] = original


async def test_review_disable_writes_denies_gated_tool(tmp_path, monkeypatch) -> None:
    """CI/无人值守环境必须硬拒绝写工具，不能依赖确认令牌。"""
    monkeypatch.setenv("REVIEW_DISABLE_WRITES", "1")
    diff = FIXTURE.read_text(encoding="utf-8")
    trace = TraceWriter(data_dir=tmp_path)
    client = SequenceClient([
        tool_response("post_review_comment", {"run_id": "gate-test"}),
        final_response(diff),
    ])
    original = REGISTRY["post_review_comment"]
    calls = []

    async def gated(state, board, store, **kwargs):
        calls.append(kwargs)
        return {"executed": True}

    REGISTRY["post_review_comment"] = (original[0], gated)
    try:
        report = await run_review(diff, Config(), client, trace)
        state, _ = trace.resume(report.run_id)
        events = trace.events(report.run_id)
    finally:
        REGISTRY["post_review_comment"] = original

    assert calls == []
    assert state.phase == "FAILED"
    assert report.stop_reason == "blocked"
    assert any(
        event.error_code == "PERMISSION_DENIED" for event in events
    )


@pytest.mark.parametrize("token", [None, "0123456789abcdef"])
async def test_gated_tool_requires_matching_confirmation_token(
    tmp_path, token
) -> None:
    diff = FIXTURE.read_text(encoding="utf-8")
    trace = TraceWriter(data_dir=tmp_path)
    client = SequenceClient([
        tool_response("run_tests", {"test_path": "tests/test_generated.py"}),
        final_response(diff),
    ])
    original = REGISTRY["run_tests"]
    calls = []

    async def gated(state, board, store, **kwargs):
        calls.append(kwargs)
        return {"passed": True}

    REGISTRY["run_tests"] = (original[0], gated)
    try:
        paused = await run_review(diff, Config(), client, trace)
        assert paused.stop_reason == "needs_human"
        resumed = await run_review(diff, Config(), client, trace, confirm=token)
    finally:
        REGISTRY["run_tests"] = original

    assert calls == []
    assert resumed.stop_reason == "needs_human"


async def test_group_a_skips_active_budget_and_group_b_enables_it(
    tmp_path, monkeypatch
) -> None:
    diff = FIXTURE.read_text(encoding="utf-8")
    calls = []

    async def tracked_budget(messages, budget, store, client, on_response=None):
        calls.append((budget, len(messages)))
        return list(messages)

    monkeypatch.setattr("review_runtime.runtime.loop.apply_budget", tracked_budget)
    client_a = SequenceClient([
        tool_response("list_hunks", {}), final_response(diff),
    ])
    report_a = await run_review(
        diff, Config(group="A"), client_a, TraceWriter(data_dir=tmp_path / "a")
    )
    assert report_a.stop_reason == "completed"
    assert calls == []

    client_b = SequenceClient([
        tool_response("list_hunks", {}), final_response(diff),
    ])
    report_b = await run_review(
        diff, Config(group="B"), client_b, TraceWriter(data_dir=tmp_path / "b")
    )
    assert report_b.stop_reason == "completed"
    assert len(calls) == 2


async def test_group_c_performs_exactly_two_self_review_rounds(tmp_path) -> None:
    diff = FIXTURE.read_text(encoding="utf-8")
    client = SequenceClient([final_response(diff) for _ in range(3)])
    trace = TraceWriter(data_dir=tmp_path)

    report = await run_review(diff, Config(group="C"), client, trace)
    _, board = trace.resume(report.run_id)

    assert report.stop_reason == "completed"
    assert client.calls == 3
    assert "self_review:2" in board.decisions


def test_loop_uses_explicit_phase_machine() -> None:
    source = inspect.getsource(_run_review_impl)
    assert "while True" not in source
    assert 'state.phase = "ACT"' in source
    assert 'state.phase = "OBSERVE"' in source
