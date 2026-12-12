import json
import subprocess
import sys
from pathlib import Path

from review_runtime.mcp_server import (
    PROTOCOL_VERSION,
    build_session,
    handle_message,
    visible_tools,
)

FIXTURE = Path("review_runtime/evals/fixtures/minimal.diff")


async def call(session, request_id, method, params=None):
    message = {"jsonrpc": "2.0", "id": request_id, "method": method}
    if params is not None:
        message["params"] = params
    return await handle_message(message, session)


async def test_initialize_negotiates_protocol_and_accepts_notifications(tmp_path) -> None:
    session = build_session("orchestrator", False, tmp_path)
    response = await call(session, 1, "initialize", {
        "protocolVersion": "2024-11-05",
        "capabilities": {},
        "clientInfo": {"name": "test-client", "version": "0"},
    })
    result = response["result"]

    assert result["protocolVersion"] == "2024-11-05"
    assert result["capabilities"] == {"tools": {"listChanged": False}}
    assert result["serverInfo"]["name"] == "review-runtime"

    unknown = await call(session, 2, "initialize", {"protocolVersion": "1999-01-01"})
    assert unknown["result"]["protocolVersion"] == PROTOCOL_VERSION

    notification = await handle_message(
        {"jsonrpc": "2.0", "method": "notifications/initialized"}, session
    )
    assert notification is None


async def test_tools_list_filters_by_role_and_write_gate(tmp_path) -> None:
    verifier = build_session("verifier", False, tmp_path)
    names = {
        tool["name"]
        for tool in (await call(verifier, 1, "tools/list"))["result"]["tools"]
    }
    assert names == {"list_hunks", "fetch_original", "verify_finding"}

    read_only = build_session("orchestrator", False, tmp_path)
    read_only_names = {tool["name"] for tool in visible_tools("orchestrator", False)}
    assert "run_tests" not in read_only_names
    assert "post_review_comment" not in read_only_names
    assert "parse_diff" in read_only_names
    assert "run_tests" in {
        tool["name"] for tool in visible_tools("orchestrator", True)
    }

    listing = (await call(read_only, 2, "tools/list"))["result"]["tools"]
    for tool in listing:
        assert tool["inputSchema"]["type"] == "object"
        assert tool["description"]


async def test_tools_call_shares_blackboard_across_requests(tmp_path) -> None:
    session = build_session("orchestrator", False, tmp_path)
    parsed = await call(session, 1, "tools/call", {
        "name": "parse_diff",
        "arguments": {"diff": FIXTURE.read_text(encoding="utf-8")},
    })
    assert parsed["result"]["isError"] is False
    assert "h00" in parsed["result"]["content"][0]["text"]

    listed = await call(session, 2, "tools/call", {
        "name": "list_hunks", "arguments": {},
    })
    hunks = json.loads(listed["result"]["content"][0]["text"])
    assert hunks[0]["hunk_id"] == "h00"
    assert hunks[0]["file"] == "app/db.py"


async def test_tools_call_permission_and_write_gate_are_structured(tmp_path) -> None:
    bug_hunter = build_session("bug_hunter", False, tmp_path)
    denied = await call(bug_hunter, 1, "tools/call", {
        "name": "parse_diff", "arguments": {"diff": ""},
    })
    error = json.loads(denied["result"]["content"][0]["text"])["error"]
    assert denied["result"]["isError"] is True
    assert error["code"] == "PERMISSION_DENIED"

    orchestrator = build_session("orchestrator", False, tmp_path)
    gated = await call(orchestrator, 2, "tools/call", {
        "name": "run_tests", "arguments": {"test_path": "tests/test_models.py"},
    })
    assert gated["result"]["isError"] is True
    assert "allow-write" in gated["result"]["content"][0]["text"]


async def test_protocol_level_errors(tmp_path) -> None:
    session = build_session("orchestrator", False, tmp_path)
    invalid = await handle_message({"id": 1, "method": "tools/list"}, session)
    assert invalid["error"]["code"] == -32600

    unknown = await call(session, 2, "prompts/list")
    assert unknown["error"]["code"] == -32601

    missing = await call(session, 3, "tools/call", {"arguments": {}})
    assert missing["error"]["code"] == -32602

    unknown_tool = await call(session, 4, "tools/call", {
        "name": "not_registered", "arguments": {},
    })
    payload = json.loads(unknown_tool["result"]["content"][0]["text"])
    assert unknown_tool["result"]["isError"] is True
    assert payload["error"]["code"] == "NOT_FOUND"


def test_stdio_server_end_to_end(tmp_path) -> None:
    messages = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize",
         "params": {"protocolVersion": "2024-11-05", "capabilities": {}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        "not-json",
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
         "params": {"name": "parse_diff", "arguments": {"diff": ""}}},
        {"jsonrpc": "2.0", "id": 4, "method": "and-unknown-method"},
    ]
    stdin = "".join(
        (message if isinstance(message, str) else json.dumps(message)) + "\n"
        for message in messages
    )
    process = subprocess.run(
        [
            sys.executable, "-m", "review_runtime.mcp_server",
            "--role", "verifier", "--data-dir", str(tmp_path),
        ],
        input=stdin,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )
    assert process.returncode == 0, process.stderr
    responses = [json.loads(line) for line in process.stdout.splitlines() if line.strip()]
    by_id = {response["id"]: response for response in responses}

    assert set(by_id) == {None, 1, 2, 3, 4}
    assert by_id[None]["error"]["code"] == -32700
    assert by_id[1]["result"]["serverInfo"]["name"] == "review-runtime"
    assert {tool["name"] for tool in by_id[2]["result"]["tools"]} == {
        "list_hunks", "fetch_original", "verify_finding",
    }
    assert by_id[3]["result"]["isError"] is True
    assert json.loads(by_id[3]["result"]["content"][0]["text"])["error"]["code"] == (
        "PERMISSION_DENIED"
    )
    assert by_id[4]["error"]["code"] == -32601
