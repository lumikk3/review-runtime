import asyncio
import json
from pathlib import Path

from pydantic import BaseModel

import review_runtime.tools  # noqa: F401
from review_runtime.config import MAX_RESULT_CHARS
from review_runtime.models import Blackboard, Hunk, RunState, ToolSpec
from review_runtime.runtime.context import count_tokens
from review_runtime.runtime.store import ContentStore
from review_runtime.runtime.tools import REGISTRY, dispatch, pack_result, register
from review_runtime.tools.diff import parse_diff

FIXTURE = Path("review_runtime/evals/fixtures/minimal.diff")
EXPECTED_ID = "5f363f231128a2b2"


def finding_args(**overrides):
    args = {
        "file": "app/db.py",
        "line_start": 4,
        "line_end": 4,
        "category": "security",
        "severity": "blocker",
        "evidence": 'return db.query(f"SELECT * FROM users WHERE id = {uid}")',
        "trigger": "untrusted uid reaches SQL",
        "suggestion": "use a parameterized query",
        "confidence": 0.98,
    }
    args.update(overrides)
    return args


def setup_runtime(tmp_path):
    return (
        RunState(run_id="tools-test", phase="ACT"),
        Blackboard(),
        ContentStore(tmp_path / "store.sqlite3"),
    )


def test_test_auditor_is_limited_to_test_bug_findings(tmp_path) -> None:
    state, board, store = setup_runtime(tmp_path)

    non_test = asyncio.run(dispatch(
        "test_auditor", "emit_finding", finding_args(category="bug"),
        state, board, store,
    ))
    assert not non_test.ok
    assert non_test.error["code"] == "INVALID_ARG"

    wrong_category = asyncio.run(dispatch(
        "test_auditor", "emit_finding",
        finding_args(file="tests/test_url.py"), state, board, store,
    ))
    assert not wrong_category.ok
    assert wrong_category.error["code"] == "INVALID_ARG"

    valid = asyncio.run(dispatch(
        "test_auditor", "emit_finding",
        finding_args(file="tests/test_url.py", category="bug"),
        state, board, store,
    ))
    assert valid.ok
    assert board.findings[0].author_role == "test_auditor"


def test_registry_has_twelve_tools_and_role_schemas() -> None:
    assert len(REGISTRY) == 12
    assert set(REGISTRY) == {
        "parse_diff", "list_hunks", "read_file_context", "fetch_original",
        "run_static_check", "get_team_rules", "emit_finding", "verify_finding",
        "dedupe_findings", "generate_test", "run_tests", "post_review_comment",
    }
    from review_runtime.runtime.tools import schemas_for_role

    verifier_schemas = schemas_for_role("verifier")
    assert {item["function"]["name"] for item in verifier_schemas} == {
        "list_hunks", "fetch_original", "verify_finding",
    }
    for item in verifier_schemas:
        assert item["type"] == "function"
        assert item["function"]["parameters"]["title"]


def test_parse_minimal_diff() -> None:
    hunks = parse_diff(FIXTURE.read_text(encoding="utf-8"))
    assert len(hunks) >= 1
    assert hunks[0].hunk_id == "h00"
    assert hunks[0].file == "app/db.py"
    assert any("f\"SELECT * FROM users" in line for line in hunks[0].added)


async def test_parse_diff_uses_runtime_original_when_model_truncates(tmp_path) -> None:
    state, board, store = setup_runtime(tmp_path)
    full = FIXTURE.read_text(encoding="utf-8")
    truncated = full[: full.index("@@") + 5]

    broken = await dispatch(
        "orchestrator", "parse_diff", {"diff": truncated}, state, board, store
    )
    assert broken.ok is False
    assert broken.error["code"] == "DIFF_UNPARSABLE"

    state.original_diff_ref = store.put(full)
    repaired = await dispatch(
        "orchestrator", "parse_diff", {"diff": truncated}, state, board, store
    )
    assert repaired.ok is True
    assert board.hunks
    assert board.hunks[0].file == "app/db.py"


async def test_dispatch_error_order_permission_and_validation(tmp_path) -> None:
    state, board, store = setup_runtime(tmp_path)
    unknown = await dispatch("nobody", "missing", {"bad": 1}, state, board, store)
    denied = await dispatch("bug_hunter", "parse_diff", {}, state, board, store)
    invalid = await dispatch(
        "bug_hunter", "read_file_context", {"hunk_id": "h00", "lines": -1},
        state, board, store,
    )

    assert unknown.error["code"] == "NOT_FOUND"
    assert denied.error["code"] == "PERMISSION_DENIED"
    assert denied.error["retryable"] is False
    assert invalid.error["code"] == "INVALID_ARG"
    assert "greater than or equal to 0" in invalid.error["message"]


async def test_idempotent_dispatch_uses_sqlite_across_steps_and_instances(tmp_path) -> None:
    state, board, store = setup_runtime(tmp_path)
    calls = []

    class EchoParams(BaseModel):
        value: str

    async def echo(state, board, store, value):
        calls.append(state.step)
        return {"value": value}

    spec = ToolSpec("test_echo", "test only", EchoParams, "read", True,
                    frozenset({"bug_hunter"}))
    register(spec, echo)
    try:
        state.step = 1
        first = await dispatch("bug_hunter", "test_echo", {"value": "x"},
                               state, board, store)
        state.step = 2
        second_store = ContentStore(store.db_path)
        second = await dispatch("bug_hunter", "test_echo", {"value": "x"},
                                state, board, second_store)
        assert first == second
        assert calls == [1]
    finally:
        REGISTRY.pop("test_echo", None)


async def test_idempotent_cache_is_scoped_to_run_and_board(tmp_path) -> None:
    store = ContentStore(tmp_path / "store.sqlite3")
    state = RunState(run_id="run-one", phase="ACT")
    board_one = Blackboard(hunks=[
        Hunk("h00", "a.py", 1, 1, ["x = 1"], [], []),
    ])
    board_two = Blackboard(hunks=[
        Hunk("h00", "b.py", 2, 2, ["y = 2"], [], []),
    ])

    first = await dispatch(
        "orchestrator", "list_hunks", {}, state, board_one, store
    )
    second = await dispatch(
        "orchestrator", "list_hunks", {}, state, board_two, store
    )

    assert "a.py" in first.content
    assert "b.py" in second.content
    assert "a.py" not in second.content


async def test_idempotent_finding_cache_does_not_drop_new_board(tmp_path) -> None:
    store = ContentStore(tmp_path / "store.sqlite3")
    args = finding_args()
    board_one = Blackboard()
    board_two = Blackboard()

    await dispatch(
        "security_auditor", "emit_finding", dict(args),
        RunState(run_id="run-one", phase="ACT"), board_one, store,
    )
    await dispatch(
        "security_auditor", "emit_finding", dict(args),
        RunState(run_id="run-two", phase="ACT"), board_two, store,
    )

    assert len(board_one.findings) == 1
    assert len(board_two.findings) == 1


async def test_parse_diff_side_effect_is_not_cached(tmp_path) -> None:
    store = ContentStore(tmp_path / "store.sqlite3")
    state = RunState(run_id="run-parse", phase="ACT")
    diff = FIXTURE.read_text(encoding="utf-8")
    board_one = Blackboard()
    board_two = Blackboard()

    await dispatch("orchestrator", "parse_diff", {"diff": diff}, state, board_one, store)
    await dispatch("orchestrator", "parse_diff", {"diff": diff}, state, board_two, store)

    assert board_one.hunks
    assert board_two.hunks


async def test_dispatch_tool_exception_is_structured(tmp_path) -> None:
    from review_runtime.runtime.errors import classify

    state, board, store = setup_runtime(tmp_path)

    class BoomParams(BaseModel):
        value: str

    async def boom(state, board, store, value):
        raise RuntimeError(f"boom:{value}")

    register(ToolSpec("test_boom", "test only", BoomParams, "read", False,
                      frozenset({"bug_hunter"})), boom)
    try:
        result = await dispatch(
            "bug_hunter", "test_boom", {"value": "x"}, state, board, store
        )
    finally:
        REGISTRY.pop("test_boom", None)

    assert result.ok is False
    assert result.error["code"] == "INTERNAL"
    assert result.error["retryable"] is False
    assert classify("UNKNOWN_CODE").strategy == "blocked"


async def test_dispatch_timeout_is_structured_and_not_cached(tmp_path) -> None:
    state, board, store = setup_runtime(tmp_path)
    calls = []

    class SlowParams(BaseModel):
        value: str

    async def slow(state, board, store, value):
        calls.append(value)
        await asyncio.sleep(0.02)
        return value

    spec = ToolSpec("test_slow", "test only", SlowParams, "read", True,
                    frozenset({"bug_hunter"}), timeout_s=0.001)
    register(spec, slow)
    try:
        first = await dispatch("bug_hunter", "test_slow", {"value": "x"},
                               state, board, store)
        second = await dispatch("bug_hunter", "test_slow", {"value": "x"},
                                state, board, store)
        assert first.error["code"] == "TIMEOUT"
        assert second.error["code"] == "TIMEOUT"
        assert calls == ["x", "x"]
    finally:
        REGISTRY.pop("test_slow", None)


def test_pack_result_truncates_and_fetches_original(tmp_path) -> None:
    store = ContentStore(tmp_path / "db")
    original = "long token sequence " * 2000
    result = pack_result(original, store)

    assert result.truncated is True
    assert result.full_size == len(original)
    assert result.ref_id is not None
    assert count_tokens(result.content) <= 2000
    assert "可用 fetch_original 查看" in result.content
    assert store.get(result.ref_id) == original


def test_pack_result_caps_tokenization_window(tmp_path) -> None:
    store = ContentStore(tmp_path / "db")
    original = "x" * 2_000_000
    result = pack_result(original, store)

    assert result.truncated is True
    assert result.full_size == len(original)
    assert result.ref_id is not None
    assert len(result.content) < MAX_RESULT_CHARS
    assert store.get(result.ref_id) == original


async def test_parse_context_emit_verify_and_dedupe(tmp_path) -> None:
    state, board, store = setup_runtime(tmp_path)
    diff = FIXTURE.read_text(encoding="utf-8")
    parsed = await dispatch("orchestrator", "parse_diff", {"diff": diff},
                            state, board, store)
    assert parsed.ok is True
    assert len(board.hunks) == 1
    assert len(board.decisions) == 1

    context = await dispatch(
        "security_auditor", "read_file_context", {"hunk_id": "h00", "lines": 5},
        state, board, store,
    )
    assert context.ok is True
    assert "4:     return db.query(f\"SELECT" in context.content

    emitted = await dispatch(
        "security_auditor", "emit_finding", finding_args(), state, board, store
    )
    assert emitted.ok is True
    assert board.findings[0].id == EXPECTED_ID

    board.hunks = []
    verified = await dispatch(
        "verifier", "verify_finding", {"finding_id": EXPECTED_ID}, state, board, store
    )
    verdict = json.loads(verified.content)
    assert verdict["status"] == "confirmed"
    assert verdict["code_exists"] is True

    deduped = await dispatch(
        "orchestrator", "dedupe_findings", {"finding_ids": [EXPECTED_ID]},
        state, board, store,
    )
    assert json.loads(deduped.content) == [EXPECTED_ID]


async def test_emit_finding_schema_error_is_not_dropped(tmp_path) -> None:
    state, board, store = setup_runtime(tmp_path)
    result = await dispatch(
        "security_auditor", "emit_finding", finding_args(line_start=5, line_end=4),
        state, board, store,
    )
    assert result.ok is False
    assert result.error["code"] == "INVALID_ARG"
    assert "line_end must >= line_start" in result.error["message"]
    assert board.findings == []


async def test_verify_finding_is_idempotent(tmp_path) -> None:
    state, board, store = setup_runtime(tmp_path)
    await dispatch(
        "orchestrator", "parse_diff",
        {"diff": FIXTURE.read_text(encoding="utf-8")}, state, board, store,
    )
    emitted = await dispatch(
        "security_auditor", "emit_finding", finding_args(), state, board, store
    )
    finding_id = json.loads(emitted.content)["id"]

    first = await dispatch(
        "verifier", "verify_finding", {"finding_id": finding_id}, state, board, store
    )
    second = await dispatch(
        "verifier", "verify_finding", {"finding_id": finding_id}, state, board, store
    )

    assert first.ok and second.ok
    assert json.loads(first.content) == json.loads(second.content)
    assert len(board.verdicts) == 1


async def test_verify_refutes_line_drift_from_original_diff(tmp_path) -> None:
    state, board, store = setup_runtime(tmp_path)
    await dispatch(
        "orchestrator", "parse_diff",
        {"diff": FIXTURE.read_text(encoding="utf-8")}, state, board, store,
    )
    args = finding_args(line_start=5, line_end=5)
    emitted = await dispatch("security_auditor", "emit_finding", args,
                             state, board, store)
    finding_id = json.loads(emitted.content)["id"]
    verified = await dispatch("verifier", "verify_finding", {"finding_id": finding_id},
                              state, board, store)
    verdict = json.loads(verified.content)
    assert verdict["code_exists"] is False
    assert verdict["status"] == "refuted"


async def test_verify_accepts_explanatory_evidence_and_ignores_spoofed_role(
    tmp_path,
) -> None:
    state, board, store = setup_runtime(tmp_path)
    await dispatch(
        "orchestrator", "parse_diff",
        {"diff": FIXTURE.read_text(encoding="utf-8")}, state, board, store,
    )
    args = finding_args(
        evidence='第 4 行把参数化查询改成了 f-string，db.query 直接内插 uid',
        author_role="Security Auditor",
        step=99,
    )
    await dispatch("security_auditor", "emit_finding", args,
                   state, board, store)
    finding = board.findings[0]
    assert finding.author_role == "security_auditor"
    assert finding.step == state.step

    verified = await dispatch("verifier", "verify_finding",
                              {"finding_id": finding.id}, state, board, store)
    verdict = json.loads(verified.content)
    assert verdict["code_exists"] is True
    assert verdict["status"] == "confirmed"

    board.findings.append(finding.model_copy(update={
        "id": "prose-only",
        "evidence": "这里存在注入风险，建议修复",
    }))
    prose = await dispatch("verifier", "verify_finding", {"finding_id": "prose-only"},
                           state, board, store)
    prose_verdict = json.loads(prose.content)
    assert prose_verdict["code_exists"] is True
    assert prose_verdict["status"] == "downgraded"


async def test_post_review_comment_defaults_to_preview(tmp_path) -> None:
    state, board, store = setup_runtime(tmp_path)
    result = await dispatch(
        "orchestrator", "post_review_comment", {"run_id": "run-1"},
        state, board, store,
    )
    payload = json.loads(result.content)
    assert payload["dry_run"] is True
    assert payload["published"] is False
    assert payload["preview"]["findings"] == []


def test_runtime_does_not_import_business_tools() -> None:
    for path in Path("review_runtime/runtime").glob("*.py"):
        assert "review_runtime.tools" not in path.read_text(encoding="utf-8"), path
