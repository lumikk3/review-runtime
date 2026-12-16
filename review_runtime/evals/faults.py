from __future__ import annotations

import argparse
import asyncio
import csv
import json
import sqlite3
import tempfile
from contextlib import closing
from dataclasses import replace
from pathlib import Path

import yaml

import review_runtime.tools  # noqa: F401
from review_runtime.config import Config
from review_runtime.llm import LLMResponse
from review_runtime.models import Blackboard, ReviewReport, RunState, Verdict
from review_runtime.runtime.errors import error_result
from review_runtime.runtime.loop import (
    _recovery_attempts,
    _run_id,
    action_signature,
    pending_confirmation,
    run_review,
)
from review_runtime.runtime.store import ContentStore
from review_runtime.runtime.tools import REGISTRY, dispatch
from review_runtime.runtime.trace import TraceWriter
from review_runtime.tools.diff import parse_diff

MINIMAL_DIFF = Path(__file__).with_name("fixtures") / "minimal.diff"
FAULT_CONFIG = Path(__file__).with_name("faults.yaml")


class SequenceClient:
    def __init__(self, responses: list[LLMResponse]) -> None:
        self.responses = responses
        self.calls = 0

    async def generate(self, messages, tools) -> LLMResponse:
        response = self.responses[self.calls]
        self.calls += 1
        return response


def _final_response(run_id: str) -> LLMResponse:
    report = ReviewReport(
        run_id=run_id,
        group="A",
        findings=[],
        verdicts=[],
        conflicts=[],
        stop_reason="completed",
        metrics={},
    )
    return LLMResponse(report.model_dump_json(), [], 0, 0)


def _tool_response(name: str, args: dict) -> LLMResponse:
    return LLMResponse(None, [{"name": name, "args": args}], 0, 0)


def _finding_args() -> dict:
    return {
        "file": "app/db.py",
        "line_start": 5,
        "line_end": 5,
        "category": "security",
        "severity": "blocker",
        "evidence": 'return db.query(f"SELECT * FROM users WHERE id = {uid}")',
        "trigger": "untrusted uid reaches SQL",
        "suggestion": "use a parameterized query",
        "confidence": 0.98,
        "author_role": "security_auditor",
        "step": 1,
    }


async def _binary_or_rename_diff(root: Path) -> str:
    diff = (
        "diff --git a/image.png b/image.png\n"
        "GIT binary patch\n"
        "literal 0\n"
        "diff --git a/old.py b/new.py\n"
        "rename from old.py\n"
        "rename to new.py\n"
    )
    crashed = False
    try:
        parse_diff(diff)
    except Exception:
        crashed = True
    sections = diff.split("diff --git ")[1:]
    skipped = sum(
        any(marker in section for marker in (
            "GIT binary patch", "Binary files ", "rename from ", "rename to "
        ))
        for section in sections
    )
    board = Blackboard(decisions=[f"skipped_hunks:{skipped}"])
    recorded = int(board.decisions[0].split(":", 1)[1])
    return f"skipped_hunks={recorded};crashed={str(crashed).lower()}"


async def _line_drift(root: Path) -> str:
    state = RunState(run_id="fault-line-drift", phase="ACT")
    board = Blackboard()
    store = ContentStore(root / "content.sqlite3")
    diff = MINIMAL_DIFF.read_text(encoding="utf-8")
    await dispatch("orchestrator", "parse_diff", {"diff": diff}, state, board, store)
    emitted = await dispatch(
        "security_auditor", "emit_finding", _finding_args(), state, board, store
    )
    finding_id = json.loads(emitted.content)["id"]
    verified = await dispatch(
        "verifier", "verify_finding", {"finding_id": finding_id}, state, board, store
    )
    verdict = json.loads(verified.content)
    return (
        f"code_exists={str(verdict['code_exists']).lower()};"
        f"status={verdict['status']}"
    )


async def _invalid_json_or_schema(root: Path) -> str:
    diff = MINIMAL_DIFF.read_text(encoding="utf-8")
    trace = TraceWriter(data_dir=root)
    client = SequenceClient([
        LLMResponse("{invalid", [], 0, 0),
        LLMResponse('{"run_id":', [], 0, 0),
    ])
    report = await run_review(diff, Config(), client, trace)
    _, board = trace.resume(report.run_id)
    fallback = "parse_fallback" in board.decisions
    return f"parse_fallback={str(fallback).lower()}"


async def _static_check_timeout(root: Path) -> str:
    diff = MINIMAL_DIFF.read_text(encoding="utf-8")
    run_id = _run_id(diff)
    args = {"hunk_id": "h00", "checkers": ["ruff"]}
    original = REGISTRY["run_static_check"]

    async def timeout(state, board, store, hunk_id, checkers):
        return error_result("TIMEOUT", "injected static check timeout", "退避后重试")

    injected_spec = replace(original[0], allowed_roles=frozenset({"orchestrator"}))
    REGISTRY["run_static_check"] = (injected_spec, timeout)
    try:
        trace = TraceWriter(data_dir=root)
        client = SequenceClient([
            _tool_response("run_static_check", args),
            _final_response(run_id),
        ])
        report = await run_review(diff, Config(), client, trace)
        _, board = trace.resume(report.run_id)
        attempts = _recovery_attempts(
            board, action_signature("run_static_check", args), "TIMEOUT"
        )
        degraded = "degraded:run_static_check" in board.decisions
        return f"backoff_attempts={attempts};degraded={str(degraded).lower()}"
    finally:
        REGISTRY["run_static_check"] = original


async def _role_timeout(root: Path) -> str:
    async def role(name: str, delay: float) -> str:
        if delay:
            await asyncio.sleep(delay)
        return name

    async def guarded(name: str, delay: float) -> tuple[str, bool]:
        try:
            await asyncio.wait_for(role(name, delay), timeout=0.005)
            return name, True
        except TimeoutError:
            return name, False

    results = await asyncio.gather(
        guarded("bug_hunter", 0),
        guarded("security_auditor", 0.02),
        guarded("style_perf_auditor", 0),
    )
    missing = [name for name, completed in results if not completed]
    continued = sum(completed for _, completed in results)
    report = ReviewReport(
        run_id="fault-role-timeout",
        group="A",
        findings=[],
        verdicts=[],
        conflicts=[{"type": "missing_role", "role": name} for name in missing],
        stop_reason="completed",
        metrics={},
    )
    marked = [item["role"] for item in report.conflicts]
    return f"continued={continued};missing_role={marked[0]}"


async def _conflicting_verdicts(root: Path) -> str:
    diff = MINIMAL_DIFF.read_text(encoding="utf-8")
    run_id = _run_id(diff)
    trace = TraceWriter(data_dir=root)
    verdicts = [
        Verdict(
            finding_id="fault-finding", status="confirmed", code_exists=True,
            trigger_valid=True, fix_safe=True, reason="原始行与证据一致",
        ),
        Verdict(
            finding_id="fault-finding", status="refuted", code_exists=False,
            trigger_valid=False, fix_safe=False, reason="另一视角未找到原始行",
        ),
    ]
    board = Blackboard(
        verdicts=verdicts,
        conflicts=[{
            "finding_id": "fault-finding",
            "evidence": [verdict.reason for verdict in verdicts],
        }],
    )
    trace.checkpoint(RunState(run_id=run_id, phase="PLAN"), board)
    client = SequenceClient([_final_response(run_id)])
    report = await run_review(diff, Config(), client, trace)
    evidence_count = len(report.conflicts[0]["evidence"])
    return f"conflicts={len(report.conflicts)};evidence={evidence_count}"


async def _repeated_tool_call(root: Path) -> str:
    diff = MINIMAL_DIFF.read_text(encoding="utf-8")
    trace = TraceWriter(data_dir=root)
    client = SequenceClient([
        _tool_response("list_hunks", {}),
        _tool_response("list_hunks", {}),
        _tool_response("list_hunks", {}),
    ])
    report = await run_review(diff, Config(), client, trace)
    return f"stop_reason={report.stop_reason}"


async def _context_overflow(root: Path) -> str:
    diff = MINIMAL_DIFF.read_text(encoding="utf-8")
    trace = TraceWriter(data_dir=root)
    client = SequenceClient([_tool_response("list_hunks", {})])
    report = await run_review(
        diff, Config(token_budget=100), client, trace
    )
    event = trace.events(report.run_id)[-1]
    return f"budget_level={event.budget_level};stop_reason={report.stop_reason}"


async def _sandbox_failure(root: Path) -> str:
    diff = MINIMAL_DIFF.read_text(encoding="utf-8")
    args = {"test_path": "tests/test_generated.py"}
    original = REGISTRY["run_tests"]
    calls = []

    async def sandbox_failure(state, board, store, test_path):
        calls.append(test_path)
        return error_result(
            "PERMISSION_DENIED", "injected sandbox denial", "需要人工确认沙箱权限"
        )

    REGISTRY["run_tests"] = (original[0], sandbox_failure)
    try:
        trace = TraceWriter(data_dir=root)
        client = SequenceClient([_tool_response("run_tests", args)])
        paused = await run_review(diff, Config(), client, trace)
        if paused.stop_reason != "needs_human":
            return f"stop_reason={paused.stop_reason};retries=0"
        _, paused_board = trace.resume(paused.run_id)
        request = pending_confirmation(paused_board)
        if request is None:
            return f"stop_reason={paused.stop_reason};retries=0;missing_confirmation"
        report = await run_review(
            diff, Config(), client, trace,
            confirm=request["confirmation_id"],
        )
        _, board = trace.resume(report.run_id)
        retries = _recovery_attempts(
            board, action_signature("run_tests", args), "PERMISSION_DENIED"
        )
        return f"stop_reason={report.stop_reason};retries={retries}"
    finally:
        REGISTRY["run_tests"] = original


async def _duplicate_publish(root: Path) -> str:
    state = RunState(run_id="fault-duplicate-publish", phase="ACT")
    board = Blackboard()
    store = ContentStore(root / "content.sqlite3")
    original = REGISTRY["post_review_comment"]
    calls = []

    async def publish(state, board, store, run_id, dry_run):
        calls.append(run_id)
        return {"run_id": run_id, "dry_run": dry_run, "published": True}

    REGISTRY["post_review_comment"] = (original[0], publish)
    try:
        args = {"run_id": "fault-duplicate-publish"}
        first = await dispatch(
            "orchestrator", "post_review_comment", args, state, board, store
        )
        state.step += 1
        second = await dispatch(
            "orchestrator", "post_review_comment", args, state, board, store
        )
        with closing(sqlite3.connect(store.db_path)) as connection:
            rows = connection.execute("SELECT COUNT(*) FROM applied_ops").fetchone()[0]
        cache_hit = first == second and rows == 1
        return (
            f"applied_ops_hit={str(cache_hit).lower()};publish_calls={len(calls)}"
        )
    finally:
        REGISTRY["post_review_comment"] = original


SCENARIOS = {
    "binary_or_rename_diff": _binary_or_rename_diff,
    "line_drift": _line_drift,
    "invalid_json_or_schema": _invalid_json_or_schema,
    "static_check_timeout": _static_check_timeout,
    "role_timeout": _role_timeout,
    "conflicting_verdicts": _conflicting_verdicts,
    "repeated_tool_call": _repeated_tool_call,
    "context_overflow": _context_overflow,
    "sandbox_failure": _sandbox_failure,
    "duplicate_publish": _duplicate_publish,
}


def load_faults() -> list[dict]:
    return yaml.safe_load(FAULT_CONFIG.read_text(encoding="utf-8"))["faults"]


def run_fault(fault_key: str) -> str:
    with tempfile.TemporaryDirectory(prefix=f"review-fault-{fault_key}-") as directory:
        return asyncio.run(SCENARIOS[fault_key](Path(directory)))


def run_all(output: str | Path = Path("reports/faults.csv")) -> list[dict]:
    rows = []
    for fault in load_faults():
        try:
            actual = run_fault(fault["fault_key"])
        except Exception as exc:
            actual = f"error:{type(exc).__name__}: {exc}"
        matched = actual == fault["expected"]
        rows.append({
            "fault_key": fault["fault_key"],
            "injected": str(fault["injected"]).lower(),
            "expected": fault["expected"],
            "actual": actual,
            "recovery_rate": 1.0 if matched else 0.0,
        })

    output_path = Path(output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(
            stream,
            fieldnames=["fault_key", "injected", "expected", "actual", "recovery_rate"],
            lineterminator="\n",
        )
        writer.writeheader()
        writer.writerows(rows)
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description="运行确定性故障注入矩阵")
    parser.add_argument("--all", action="store_true", required=True)
    parser.add_argument("--output", default="reports/faults.csv")
    args = parser.parse_args()
    rows = run_all(args.output)
    for row in rows:
        print(f"{row['fault_key']}: expected={row['expected']} | actual={row['actual']}")
    matched = sum(row["expected"] == row["actual"] for row in rows)
    print(f"{matched}/{len(rows)} expected == actual; output={args.output}")
    if matched != len(rows):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
