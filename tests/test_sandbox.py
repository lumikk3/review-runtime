import json
from pathlib import Path

import review_runtime.tools  # noqa: F401

from review_runtime.models import Blackboard, RunState
from review_runtime.runtime.store import ContentStore
from review_runtime.runtime.tools import REGISTRY, dispatch
from review_runtime.tools import publish

FIXTURE = Path("review_runtime/evals/fixtures/minimal.diff")


def finding_args() -> dict:
    return {
        "file": "app/db.py",
        "line_start": 4,
        "line_end": 4,
        "category": "security",
        "severity": "blocker",
        "evidence": 'return db.query(f"SELECT * FROM users WHERE id = {uid}")',
        "trigger": "untrusted uid reaches SQL",
        "suggestion": "use a parameterized query",
        "confidence": 0.98,
        "author_role": "security_auditor",
        "step": 1,
    }


async def prepare(tmp_path):
    state = RunState(run_id="sandbox-test", phase="ACT")
    board = Blackboard()
    store = ContentStore(tmp_path / "store.sqlite3")
    parsed = await dispatch(
        "orchestrator", "parse_diff",
        {"diff": FIXTURE.read_text(encoding="utf-8")}, state, board, store,
    )
    assert parsed.ok is True
    emitted = await dispatch(
        "security_auditor", "emit_finding", finding_args(), state, board, store
    )
    assert emitted.ok is True
    return state, board, store, board.findings[0].id


async def test_generate_test_is_deterministic_and_stores_draft(tmp_path) -> None:
    state, board, store, finding_id = await prepare(tmp_path)
    first = await dispatch(
        "orchestrator", "generate_test", {"finding_id": finding_id},
        state, board, store,
    )
    second = await dispatch(
        "orchestrator", "generate_test", {"finding_id": finding_id},
        state, board, store,
    )
    payload = json.loads(first.content)

    assert first.ok is True
    assert first.content == second.content
    assert payload["enabled"] is True
    assert payload["finding_id"] == finding_id
    assert payload["test_path"].startswith("tests/review/test_")
    assert payload["test_path"].endswith("_regression.py")
    assert finding_id in payload["draft"]
    assert payload["draft"].startswith('"""回归测试草稿')
    assert "pytest.fail(" in payload["draft"]
    assert "# 触发条件: untrusted uid reaches SQL" in payload["draft"]
    assert store.get(payload["ref_id"]) == payload["draft"]

    identifier = Path(payload["test_path"]).stem
    assert identifier.split("_")[1] == "security"


async def test_generate_test_unknown_finding_is_not_found(tmp_path) -> None:
    state, board, store, _ = await prepare(tmp_path)
    result = await dispatch(
        "orchestrator", "generate_test", {"finding_id": "missing"},
        state, board, store,
    )
    assert result.ok is False
    assert result.error["code"] == "NOT_FOUND"


async def test_run_tests_without_docker_is_structured_error(tmp_path, monkeypatch) -> None:
    state, board, store, finding_id = await prepare(tmp_path)
    draft = json.loads((await dispatch(
        "orchestrator", "generate_test", {"finding_id": finding_id},
        state, board, store,
    )).content)
    monkeypatch.setattr(publish, "_docker_executable", lambda: None)

    result = await dispatch(
        "orchestrator", "run_tests", {"test_path": draft["ref_id"]},
        state, board, store,
    )
    assert result.ok is False
    assert result.error["code"] == "NOT_FOUND"
    assert result.error["retryable"] is True
    assert "docker" in result.error["message"]


async def test_run_tests_materializes_draft_and_hardens_sandbox(tmp_path, monkeypatch) -> None:
    state, board, store, finding_id = await prepare(tmp_path)
    draft = json.loads((await dispatch(
        "orchestrator", "generate_test", {"finding_id": finding_id},
        state, board, store,
    )).content)
    captured = {}

    async def fake_execute(command, timeout_s):
        captured["command"] = command
        captured["timeout_s"] = timeout_s
        mount = command[command.index("-v") + 1]
        directory = Path(mount[: -len(":/sandbox:ro")])
        captured["content"] = (directory / command[-1]).read_text(encoding="utf-8")
        return 0, "1 passed in 0.01s", "", False

    monkeypatch.setattr(publish, "_docker_executable", lambda: "docker")
    monkeypatch.setattr(publish, "_execute", fake_execute)

    result = await dispatch(
        "orchestrator", "run_tests", {"test_path": draft["ref_id"]},
        state, board, store,
    )
    payload = json.loads(result.content)

    assert result.ok is True
    assert payload["passed"] is True
    assert payload["exit_code"] == 0
    assert payload["sandbox"]["network"] == "none"
    assert payload["sandbox"]["read_only"] is True
    assert payload["sandbox"]["timeout_s"] == publish.SANDBOX_TIMEOUT_S
    assert captured["content"] == draft["draft"]
    command = captured["command"]
    assert command[0] == "docker"
    assert "--network=none" in command
    assert "--read-only" in command
    assert command[command.index("-v") + 1].endswith(":/sandbox:ro")
    assert command[command.index("-w") + 1] == "/sandbox"
    assert "--cap-drop" in command
    assert captured["timeout_s"] == publish.SANDBOX_TIMEOUT_S


async def test_run_tests_returns_failed_tests_as_result(tmp_path, monkeypatch) -> None:
    state, board, store, _ = await prepare(tmp_path)
    test_file = tmp_path / "test_demo.py"
    test_file.write_text("def test_demo():\n    assert False\n", encoding="utf-8")

    async def fake_execute(command, timeout_s):
        return 1, "1 failed in 0.02s", "", False

    monkeypatch.setattr(publish, "_docker_executable", lambda: "docker")
    monkeypatch.setattr(publish, "_execute", fake_execute)

    result = await dispatch(
        "orchestrator", "run_tests", {"test_path": str(test_file)},
        state, board, store,
    )
    payload = json.loads(result.content)
    assert result.ok is True
    assert payload["passed"] is False
    assert payload["exit_code"] == 1
    assert "1 failed" in payload["stdout"]


async def test_run_tests_daemon_error_and_timeout_are_structured(tmp_path, monkeypatch) -> None:
    state, board, store, _ = await prepare(tmp_path)
    test_file = tmp_path / "test_demo.py"
    test_file.write_text("def test_demo():\n    assert True\n", encoding="utf-8")
    monkeypatch.setattr(publish, "_docker_executable", lambda: "docker")

    async def daemon_error(command, timeout_s):
        return 1, "", "docker: error during connect: cannot find pipe dockerDesktopLinuxEngine", False

    monkeypatch.setattr(publish, "_execute", daemon_error)
    failed = await dispatch(
        "orchestrator", "run_tests", {"test_path": str(test_file)},
        state, board, store,
    )
    assert failed.ok is False
    assert failed.error["code"] == "NOT_FOUND"
    assert "error during connect" in failed.error["message"]

    async def timed_out(command, timeout_s):
        return None, "", "", True

    monkeypatch.setattr(publish, "_execute", timed_out)
    timeout = await dispatch(
        "orchestrator", "run_tests", {"test_path": str(test_file)},
        state, board, store,
    )
    assert timeout.ok is False
    assert timeout.error["code"] == "TIMEOUT"


async def test_run_tests_requires_pytest_in_image(tmp_path, monkeypatch) -> None:
    state, board, store, _ = await prepare(tmp_path)
    test_file = tmp_path / "test_demo.py"
    test_file.write_text("def test_demo():\n    assert True\n", encoding="utf-8")
    monkeypatch.setattr(publish, "_docker_executable", lambda: "docker")

    async def missing_pytest(command, timeout_s):
        return 1, "", "/usr/local/bin/python: No module named pytest", False

    monkeypatch.setattr(publish, "_execute", missing_pytest)
    result = await dispatch(
        "orchestrator", "run_tests", {"test_path": str(test_file)},
        state, board, store,
    )
    assert result.ok is False
    assert result.error["code"] == "NOT_FOUND"
    assert "pytest" in result.error["message"]
    assert "sandbox.Dockerfile" in result.error["hint"]


async def test_run_tests_missing_path_is_not_found(tmp_path, monkeypatch) -> None:
    state, board, store, _ = await prepare(tmp_path)
    monkeypatch.setattr(publish, "_docker_executable", lambda: "docker")
    result = await dispatch(
        "orchestrator", "run_tests", {"test_path": "tests/not_exists.py"},
        state, board, store,
    )
    assert result.ok is False
    assert result.error["code"] == "NOT_FOUND"


def test_phase5_tool_specs_keep_contract() -> None:
    generate_spec, _ = REGISTRY["generate_test"]
    run_spec, _ = REGISTRY["run_tests"]

    assert generate_spec.risk == "read"
    assert generate_spec.idempotent is True
    assert generate_spec.allowed_roles == frozenset({"orchestrator"})
    assert run_spec.risk == "write"
    assert run_spec.idempotent is True
    assert run_spec.allowed_roles == frozenset({"orchestrator"})
    assert run_spec.timeout_s > 60.0
    assert len(REGISTRY) == 12
