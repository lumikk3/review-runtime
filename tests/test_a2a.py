import json
import subprocess
import sys
from pathlib import Path

import pytest

from review_runtime.a2a import (
    A2AError,
    agent_card,
    extract_request,
    message_send,
    message_stream,
    task_id_for,
    tasks_get,
)

FIXTURE = Path("review_runtime/evals/fixtures/minimal.diff").resolve()


def user_message(diff=None, text=None, group=None, message_id="msg-1"):
    parts = []
    if diff is not None:
        data = {"diff": diff}
        if group is not None:
            data["group"] = group
        parts.append({"kind": "data", "data": data})
    if text is not None:
        parts.append({"kind": "text", "text": text})
    return {
        "kind": "message",
        "role": "user",
        "messageId": message_id,
        "parts": parts,
    }


def test_agent_card_declares_skill_and_modes() -> None:
    card = agent_card("http://example.test/a2a")

    assert card["name"] == "code-review-runtime"
    assert card["url"] == "http://example.test/a2a"
    assert card["capabilities"]["streaming"] is True
    assert card["defaultInputModes"] == ["application/json", "text/plain"]
    assert card["defaultOutputModes"] == ["application/json", "text/markdown"]
    skill = card["skills"][0]
    assert skill["id"] == "code-review"
    assert "diff" in skill["description"]
    assert skill["inputModes"] == card["defaultInputModes"]


def test_extract_request_accepts_data_text_and_metadata_group() -> None:
    data_request = extract_request(user_message(diff="diff-body", group="D"))
    assert data_request["diff"] == "diff-body"
    assert data_request["group"] == "D"

    text_request = extract_request(user_message(text="diff-body"))
    assert text_request["group"] == "A"

    metadata_message = user_message(diff="diff-body")
    metadata_message["metadata"] = {"group": "B"}
    assert extract_request(metadata_message)["group"] == "B"


def test_extract_request_rejects_invalid_messages() -> None:
    cases = [
        {"kind": "task", "role": "user", "messageId": "m", "parts": []},
        {"kind": "message", "role": "agent", "messageId": "m", "parts": []},
        {"kind": "message", "role": "user", "messageId": " ", "parts": []},
        {"kind": "message", "role": "user", "messageId": "m", "parts": []},
        user_message(text="   "),
        user_message(diff="x", group="Z"),
    ]
    for message in cases:
        with pytest.raises(A2AError) as excinfo:
            extract_request(message)
        assert excinfo.value.code == -32602


async def test_message_send_returns_task_with_artifacts(tmp_path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    diff = FIXTURE.read_text(encoding="utf-8")

    task = await message_send(
        {"message": user_message(diff=diff)}, data_dir=tmp_path / "data"
    )

    assert task["kind"] == "task"
    assert task["id"] == task_id_for("msg-1", diff, "A")
    assert task["contextId"] == task["id"]
    assert task["status"]["state"] == "completed"
    assert task["metadata"]["group"] == "A"
    assert task["metadata"]["run_id"].startswith("review-")
    assert task["status"]["message"]["role"] == "agent"
    assert [message["role"] for message in task["history"]] == ["user", "agent"]

    artifacts = {artifact["name"]: artifact for artifact in task["artifacts"]}
    assert set(artifacts) == {"review-report.json", "review-summary.md"}
    report_part = artifacts["review-report.json"]["parts"][0]
    assert report_part["kind"] == "data"
    assert report_part["data"]["run_id"] == task["metadata"]["run_id"]
    summary = artifacts["review-summary.md"]["parts"][0]
    assert summary["kind"] == "text"
    assert task["metadata"]["run_id"] in summary["text"]

    again = await message_send(
        {"message": user_message(diff=diff)}, data_dir=tmp_path / "data"
    )
    assert again["id"] == task["id"]
    assert again["status"]["state"] == "completed"
    assert again["artifacts"] == task["artifacts"]


async def test_message_send_reports_failure_as_task(tmp_path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("LLM_API_KEY", raising=False)

    task = await message_send(
        {"message": user_message(diff="这不是 unified diff\n")},
        data_dir=tmp_path / "data",
    )

    assert task["status"]["state"] == "failed"
    assert task["artifacts"] == []
    assert task["status"]["message"]["parts"][0]["text"]


async def test_tasks_get_loads_persistent_task_and_validates_params(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    diff = FIXTURE.read_text(encoding="utf-8")
    task = await message_send(
        {"message": user_message(diff=diff)}, data_dir=tmp_path / "data"
    )

    assert tasks_get({"id": task["id"]}, data_dir=tmp_path / "data") == task
    limited = tasks_get(
        {"id": task["id"], "historyLength": 1}, data_dir=tmp_path / "data"
    )
    assert len(limited["history"]) == 1
    assert tasks_get(
        {"id": task["id"], "historyLength": 0}, data_dir=tmp_path / "data"
    )["history"] == []

    for params in (
        {}, {"id": "../secret"}, {"id": task["id"], "historyLength": -1},
        {"id": task["id"], "historyLength": True},
    ):
        with pytest.raises(A2AError) as excinfo:
            tasks_get(params, data_dir=tmp_path / "data")
        assert excinfo.value.code == -32602
    with pytest.raises(A2AError) as excinfo:
        tasks_get({"id": "task-0000000000000000"}, data_dir=tmp_path / "data")
    assert excinfo.value.code == -32001


async def test_message_stream_emits_real_states_artifacts_and_persists_final(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    diff = FIXTURE.read_text(encoding="utf-8")
    params = {"message": user_message(diff=diff, message_id="stream-1")}

    events = [
        event async for event in message_stream(params, data_dir=tmp_path / "data")
    ]

    assert [event["kind"] for event in events] == [
        "task", "status-update", "artifact-update", "artifact-update",
        "status-update",
    ]
    assert events[0]["status"]["state"] == "submitted"
    assert events[1]["status"]["state"] == "working"
    assert events[1]["final"] is False
    assert {event["artifact"]["name"] for event in events[2:4]} == {
        "review-report.json", "review-summary.md",
    }
    assert all(event["lastChunk"] is True for event in events[2:4])
    assert events[-1]["status"]["state"] == "completed"
    assert events[-1]["final"] is True

    stored = tasks_get({"id": events[0]["id"]}, data_dir=tmp_path / "data")
    assert stored["status"] == events[-1]["status"]
    assert stored["artifacts"] == [event["artifact"] for event in events[2:4]]


async def test_message_stream_persists_failure_without_artifacts(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    params = {"message": user_message(diff="invalid", message_id="stream-failure")}

    events = [
        event async for event in message_stream(params, data_dir=tmp_path / "data")
    ]

    assert [event["kind"] for event in events] == [
        "task", "status-update", "status-update",
    ]
    assert events[-1]["status"]["state"] == "failed"
    stored = tasks_get({"id": events[0]["id"]}, data_dir=tmp_path / "data")
    assert stored["status"]["state"] == "failed"
    assert stored["artifacts"] == []


def test_cli_message_stream_and_tasks_get(tmp_path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    data_dir = tmp_path / "data"
    stream_request = {
        "jsonrpc": "2.0", "id": 1, "method": "message/stream",
        "params": {"message": user_message(
            diff=FIXTURE.read_text(encoding="utf-8"), message_id="cli-stream",
        )},
    }
    process = subprocess.run(
        [sys.executable, "-m", "review_runtime.a2a", "--data-dir", str(data_dir)],
        input=json.dumps(stream_request), capture_output=True, text=True,
        encoding="utf-8", timeout=60,
    )
    assert process.returncode == 0, process.stderr
    events = [json.loads(line) for line in process.stdout.splitlines()]
    assert events[0]["kind"] == "task"
    assert events[-1]["kind"] == "status-update"
    assert events[-1]["final"] is True

    get_request = {
        "jsonrpc": "2.0", "id": 2, "method": "tasks/get",
        "params": {"id": events[0]["id"], "historyLength": 1},
    }
    process = subprocess.run(
        [sys.executable, "-m", "review_runtime.a2a", "--data-dir", str(data_dir)],
        input=json.dumps(get_request), capture_output=True, text=True,
        encoding="utf-8", timeout=60,
    )
    assert process.returncode == 0, process.stderr
    task = json.loads(process.stdout)
    assert task["id"] == events[0]["id"]
    assert task["status"]["state"] == "completed"
    assert len(task["history"]) == 1


def test_cli_prints_agent_card() -> None:
    process = subprocess.run(
        [sys.executable, "-m", "review_runtime.a2a", "--card"],
        capture_output=True, text=True, encoding="utf-8", timeout=60,
    )
    assert process.returncode == 0, process.stderr
    card = json.loads(process.stdout)
    assert card["skills"][0]["id"] == "code-review"
