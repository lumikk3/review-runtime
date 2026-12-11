import sqlite3

import pytest
from pydantic import ValidationError

from review_runtime.config import CROP_PRIORITY, PINNED_KINDS
from review_runtime.llm import (
    LLMResponse,
    OpenAICompatibleClient,
    ReplayClient,
    create_client,
)
from review_runtime.models import (
    Blackboard,
    Finding,
    Hunk,
    RunState,
    TraceEvent,
)
from review_runtime.runtime.store import ContentStore
from review_runtime.runtime.trace import TraceWriter


def make_finding(**overrides) -> Finding:
    values = {
        "id": "5f363f231128a2b2",
        "file": "app/db.py",
        "line_start": 4,
        "line_end": 4,
        "category": "security",
        "severity": "blocker",
        "evidence": "f-string SQL query",
        "trigger": "untrusted uid",
        "suggestion": "use a parameterized query",
        "confidence": 0.98,
        "author_role": "security_auditor",
        "step": 1,
    }
    values.update(overrides)
    return Finding(**values)


def test_model_schema_export_and_validation() -> None:
    schema = Finding.model_json_schema()
    assert schema["title"] == "Finding"
    assert schema["properties"]["confidence"]["maximum"] == 1.0
    assert make_finding().line_end == 4
    with pytest.raises(ValidationError, match="line_end must >= line_start"):
        make_finding(line_start=5, line_end=4)
    with pytest.raises(ValidationError):
        make_finding(confidence=1.01)
    with pytest.raises(ValidationError):
        make_finding(category="unknown")
    assert "summary" not in CROP_PRIORITY
    assert "summary" in PINNED_KINDS


def test_content_store_round_trip_is_deterministic(tmp_path) -> None:
    db_path = tmp_path / "content.sqlite3"
    store = ContentStore(db_path)
    text = "原始 diff\n第二行"
    ref_id = store.put(text)

    assert len(ref_id) == 16
    assert store.put(text) == ref_id
    assert store.get(ref_id) == text
    assert store.get("missing") is None
    assert ContentStore(db_path).get(ref_id) == text


def test_sample_trace_events_resume_and_replay(tmp_path) -> None:
    trace = TraceWriter(data_dir=tmp_path)
    events = trace.events("sample")
    state, board = trace.resume("sample")
    replay = ReplayClient(run_id="sample", data_dir=tmp_path)

    assert len(events) == 1
    assert events[0].run_id == "sample"
    assert state.phase == "DONE"
    assert state.stop_reason == "completed"
    assert state.used_tokens == 150
    assert isinstance(board.hunks[0], Hunk)
    assert isinstance(board.findings[0], Finding)
    assert board.findings[0].id == board.verdicts[0].finding_id

    import asyncio
    response = asyncio.run(replay.generate([], []))
    assert response == LLMResponse("样例回放完成", [], 120, 30)


def test_trace_round_trip_and_index_rebuild(tmp_path) -> None:
    trace = TraceWriter(data_dir=tmp_path)
    event = TraceEvent(
        step=2,
        run_id="roundtrip",
        role="orchestrator",
        phase="OBSERVE",
        input_tokens=10,
        output_tokens=5,
        tool=None,
        args_hash=None,
        result_size=0,
        latency_ms=3.5,
        error_code=None,
        budget_level="normal",
        context_watermark=0.1,
    )
    state = RunState(run_id="roundtrip", phase="OBSERVE", step=2)
    board = Blackboard(
        hunks=[Hunk("h00", "app.py", 1, 1, ["+x"], [], [])],
        findings=[make_finding(file="app.py", line_start=1, line_end=1)],
    )
    response = LLMResponse("done", [], 10, 5)

    trace.emit(event)
    trace.record_response("roundtrip", 2, "orchestrator", response)
    trace.checkpoint(state, board)

    assert trace.events("roundtrip") == [event]
    assert trace.responses("roundtrip") == [response]
    resumed_state, resumed_board = trace.resume("roundtrip")
    assert resumed_state == state
    assert resumed_board == board

    trace.rebuild_index()
    with sqlite3.connect(trace.db_path) as connection:
        count = connection.execute("SELECT COUNT(*) FROM trace_events").fetchone()[0]
    assert count == 1


def test_resume_from_events_without_checkpoint(tmp_path) -> None:
    trace = TraceWriter(data_dir=tmp_path)
    event = TraceEvent(3, "events-only", "orchestrator", "PLAN", 7, 2,
                       None, None, 0, 1.0, None, "normal", 0.5)
    trace.emit(event)

    state, board = trace.resume("events-only")
    assert state.step == 3
    assert state.phase == "PLAN"
    assert state.used_tokens == 9
    assert state.context_peak == 16_000
    assert board == Blackboard()


def test_client_factory_selects_replay_without_api_key(monkeypatch, tmp_path) -> None:
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    client = create_client(data_dir=tmp_path)
    assert isinstance(client, ReplayClient)


def test_client_factory_selects_openai_with_api_key(monkeypatch) -> None:
    monkeypatch.setenv("LLM_API_KEY", "test-only-key")
    monkeypatch.setenv("LLM_MODEL", "test-model")
    client = create_client()
    assert isinstance(client, OpenAICompatibleClient)
    assert client.model == "test-model"
