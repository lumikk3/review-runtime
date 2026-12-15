from __future__ import annotations

import asyncio
import json

from review_runtime import a2a, mcp_server
from review_runtime.dashboard.bundle import build_bundle
from review_runtime.models import ReviewReport


def test_mcp_initialize_and_denied_write_are_recorded(tmp_path):
    session = mcp_server.build_session("orchestrator", False, tmp_path)

    async def run():
        await mcp_server.handle_message({
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": "2024-11-05"},
        }, session)
        await mcp_server.handle_message({
            "jsonrpc": "2.0", "id": 2, "method": "tools/call",
            "params": {"name": "post_review_comment", "arguments": {}},
        }, session)

    asyncio.run(run())

    records = [
        json.loads(line)
        for line in (tmp_path / "protocol.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    methods = [r["method"] for r in records]
    assert "initialize" in methods
    denied = [r for r in records if r["tool"] == "post_review_comment"]
    assert denied and denied[0]["is_error"] is True
    assert "PERMISSION_DENIED" in json.dumps(denied[0], ensure_ascii=False)


def test_a2a_message_flow_records_task_states(tmp_path, monkeypatch):
    monkeypatch.setattr(a2a, "create_client", lambda *a, **k: object())

    async def fake_run_review(diff, config, client, trace):
        return ReviewReport(
            run_id="run-a2a-demo",
            group="D",
            findings=[],
            verdicts=[],
            conflicts=[],
            stop_reason="completed",
            metrics={"steps": 1.0},
        )

    monkeypatch.setattr(a2a, "run_review", fake_run_review)

    params = {
        "message": {
            "kind": "message",
            "role": "user",
            "messageId": "m-1",
            "parts": [{"kind": "text", "text": "--- a/x.py\n+++ b/x.py\n"}],
            "metadata": {"group": "D"},
        }
    }
    data_dir = tmp_path / ".review_data"
    task = asyncio.run(a2a.message_send(params, data_dir=str(data_dir)))

    assert task["status"]["state"] == "completed"
    protocol = [
        json.loads(line)
        for line in (data_dir / "protocol.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    states = [e.get("state") for e in protocol if e["direction"] == "task-state"]
    assert "submitted" in states and "working" in states and "completed" in states

    task_files = list((data_dir / "a2a-tasks").glob("*.json"))
    assert task_files

    bundle = build_bundle([tmp_path])
    assert bundle["a2a_tasks"][0]["state"] == "completed"
    assert bundle["a2a_tasks"][0]["history"]
    assert any(e["protocol"] == "a2a" for e in bundle["protocol_events"])
