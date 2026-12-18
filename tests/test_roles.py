import asyncio
import inspect
import json
from pathlib import Path

import review_runtime.tools  # noqa: F401
from review_runtime.aggregation.report import write_report
from review_runtime.config import GROUP_CONFIGS, Config, config_for_group
from review_runtime.llm import LLMResponse, ReplayClient
from review_runtime.models import Blackboard, Finding, Message, RunState
from review_runtime.runtime.loop import _run_id, run_review
from review_runtime.runtime.roles import (
    ROLE_SPECS,
    _run_role,
    publish,
    reviewer_messages,
    run_multi_role,
    verifier_messages,
)
from review_runtime.runtime.store import ContentStore
from review_runtime.runtime.trace import TraceWriter

FIXTURE = Path(__file__).resolve().parents[1] / "review_runtime/evals/fixtures/minimal.diff"
FINDING_ID = "5f363f231128a2b2"


def finding_args():
    return {
        "file": "app/db.py",
        "line_start": 4,
        "line_end": 4,
        "category": "security",
        "severity": "blocker",
        "evidence": 'return db.query(f"SELECT * FROM users WHERE id = {uid}")',
        "trigger": "不可信 uid 被直接插入 SQL 查询",
        "suggestion": "使用参数化查询传递 uid",
        "confidence": 0.98,
    }


def make_finding(**overrides):
    return Finding(
        id=FINDING_ID, author_role="security_auditor", step=1,
        **finding_args(), **overrides,
    )


class ConcurrentRoleClient:
    def __init__(self, diff):
        self.diff = diff
        self.active = 0
        self.max_active = 0
        self.calls = []
        self.histories = {}

    async def generate(self, messages, tools):
        names = {item["function"]["name"] for item in tools}
        system = messages[0].content
        if "parse_diff" in names:
            role = "orchestrator"
        elif "verify_finding" in names:
            role = "verifier"
        elif "Security Auditor" in system:
            role = "security_auditor"
        elif "Style/Perf Auditor" in system:
            role = "style_perf_auditor"
        else:
            role = "bug_hunter"
        self.calls.append(role)
        self.histories.setdefault(role, []).append(list(messages))
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        await asyncio.sleep(0.01)
        self.active -= 1
        if role == "orchestrator":
            return LLMResponse(
                None, [{"name": "parse_diff", "args": {"diff": self.diff}}], 2, 1
            )
        if role == "security_auditor":
            return LLMResponse(
                None, [{"name": "emit_finding", "args": finding_args()}], 2, 1
            )
        if role == "verifier":
            return LLMResponse(
                None, [{"name": "verify_finding", "args": {"finding_id": FINDING_ID}}],
                2, 1,
            )
        return LLMResponse("没有具备证据的 finding", [], 2, 1)


def test_publish_deduplicates_same_conflict() -> None:
    board = Blackboard()
    conflict = {"finding_id": "f-1", "kind": "hunk_id_mismatch", "note": "same"}

    publish(board, "conflict", conflict, "verifier", 1.0, 1)
    publish(board, "conflict", dict(conflict), "verifier", 1.0, 2)

    assert board.conflicts == [conflict]


def test_role_specs_match_m5_tool_boundaries() -> None:
    assert set(ROLE_SPECS) == {
        "orchestrator", "bug_hunter", "security_auditor",
        "style_perf_auditor", "test_auditor", "verifier",
    }
    assert ROLE_SPECS["orchestrator"].max_steps == 8
    assert ROLE_SPECS["verifier"].max_steps == 4
    assert ROLE_SPECS["test_auditor"].allowed_tools == frozenset({
        "list_hunks", "read_file_context", "emit_finding",
    })
    assert "emit_finding" not in ROLE_SPECS["orchestrator"].allowed_tools
    assert ROLE_SPECS["verifier"].allowed_tools == frozenset({
        "list_hunks", "fetch_original", "verify_finding",
    })
    for spec in ROLE_SPECS.values():
        prompt = Path(__file__).resolve().parents[1] / "review_runtime" / spec.prompt_path
        assert prompt.is_file()


def test_publish_writes_structured_finding_and_source_fact() -> None:
    board = Blackboard()
    finding = make_finding()
    source = "security_auditor:emit_finding(file=app/db.py)@step1"

    publish(board, "finding", finding, source, finding.confidence, 1)

    assert board.findings == [finding]
    fact_record = next(item for item in board.decisions if item.startswith("fact:"))
    payload = json.loads(fact_record[len("fact:"):])
    assert payload["key"] == "finding"
    assert payload["fact"]["source"] == source
    assert payload["fact"]["confidence"] == 0.98
    assert payload["fact"]["step"] == 1


def test_verifier_messages_contain_only_finding_original_and_prompt() -> None:
    finding = make_finding()
    original = FIXTURE.read_text(encoding="utf-8")
    reviewer = reviewer_messages("bug_hunter", original)
    reviewer.append(Message("assistant", "其他角色的秘密推理", 5, "thought"))

    messages = verifier_messages(finding, original)

    assert len(messages) == 2
    assert all(message.kind != "thought" for message in messages)
    assert all("其他角色的秘密推理" not in message.content for message in messages)
    payload = json.loads(messages[1].content)
    assert set(payload) == {"finding", "fetch_original_result"}
    assert payload["finding"] == finding.model_dump(mode="json")
    assert payload["fetch_original_result"] == original


async def test_d_group_runs_three_perspectives_in_parallel_with_isolated_verifier(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.chdir(tmp_path)
    diff = FIXTURE.read_text(encoding="utf-8")
    trace = TraceWriter(data_dir=tmp_path / "data")
    client = ConcurrentRoleClient(diff)

    report = await run_review(diff, Config(group="D"), client, trace)

    assert report.stop_reason == "completed"
    assert report.findings[0].id == FINDING_ID
    assert report.verdicts[0].code_exists is True
    assert client.max_active == 3
    assert set(client.histories) == {
        "orchestrator", "bug_hunter", "security_auditor",
        "style_perf_auditor", "verifier",
    }
    reviewer_histories = [
        client.histories[role][0]
        for role in ("bug_hunter", "security_auditor", "style_perf_auditor")
    ]
    assert len({id(history) for history in reviewer_histories}) == 3
    assert all(len(history) == 2 for history in reviewer_histories)
    verifier_history = client.histories["verifier"][0]
    assert len(verifier_history) == 2
    assert all(message.kind != "thought" for message in verifier_history)
    assert all("Security Auditor" not in message.content for message in verifier_history)
    assert "asyncio.gather" in inspect.getsource(run_multi_role)
    assert "asyncio.Semaphore(CONCURRENCY)" in inspect.getsource(run_multi_role)


async def test_dprime_verifier_receives_only_the_ablated_reviewer_thought(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.chdir(tmp_path)
    diff = FIXTURE.read_text(encoding="utf-8")
    trace = TraceWriter(data_dir=tmp_path / "data")
    client = ConcurrentRoleClient(diff)

    report = await run_review(diff, Config(group="Dprime"), client, trace)

    assert report.stop_reason == "completed"
    verifier_history = client.histories["verifier"][0]
    payload = json.loads(verifier_history[1].content)
    assert "reviewer_thought" in payload
    assert "emit_finding" in payload["reviewer_thought"]
    assert "Dprime" in verifier_history[0].content


async def test_d_group_replay_produces_expected_security_report(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.chdir(tmp_path)
    diff = FIXTURE.read_text(encoding="utf-8")
    run_id = _run_id(diff, "D")
    trace = TraceWriter(data_dir=tmp_path / "data")
    client = ReplayClient(run_id, data_dir=tmp_path / "replay")

    report = await run_review(diff, Config(group="D"), client, trace)

    assert report.stop_reason == "completed"
    assert len(report.findings) == 1
    finding = report.findings[0]
    assert finding.category == "security"
    assert finding.line_start == 4
    assert 'f"SELECT * FROM users' in finding.evidence
    assert report.verdicts[0].status == "confirmed"
    assert report.verdicts[0].code_exists is True
    tool_events = [event for event in trace.events(run_id) if event.tool]
    assert tool_events
    assert all(event.args_hash for event in tool_events)
    state, _ = trace.resume(run_id)
    assert state.max_steps == GROUP_CONFIGS["D"]["max_steps"]
    assert state.token_budget == GROUP_CONFIGS["D"]["token_budget"]
    write_report(report, tmp_path / "reports")
    saved = json.loads((tmp_path / "reports" / f"{run_id}.json").read_text(encoding="utf-8"))
    assert saved["run_id"] == run_id

def test_config_for_group_enables_live_features_only() -> None:
    live = config_for_group("Dprecision", live=True)
    assert live.precision_mode is True
    assert live.test_auditor is True
    assert live.test_auditor_token_budget == 40_000
    replay = config_for_group("Dprecision", live=False)
    assert replay.precision_mode is False
    assert replay.test_auditor is False
    assert replay.test_auditor_token_budget is None


async def test_test_auditor_role_stops_at_its_own_token_budget(tmp_path) -> None:
    class BudgetClient:
        calls = 0

        async def generate(self, messages, tools):
            self.calls += 1
            return LLMResponse(
                None, [{"name": "list_hunks", "args": {"hunk_id": "h1"}}], 10, 0
            )

    client = BudgetClient()
    trace = TraceWriter(data_dir=tmp_path / "data")
    board = Blackboard()
    parent = RunState(run_id="review-budget", phase="PLAN", token_budget=1000)
    state = await _run_role(
        "test_auditor", reviewer_messages("test_auditor", FIXTURE.read_text()),
        client, trace, board, ContentStore(tmp_path / "content.sqlite3"), parent,
        role_token_budget=25,
    )
    assert client.calls == 3
    assert state.used_tokens == 30
    assert state.stop_reason is None
    assert any(item.startswith("role_budget:test_auditor") for item in board.decisions)
