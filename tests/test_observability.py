from __future__ import annotations

import asyncio
import json

import review_runtime.tools  # noqa: F401  触发工具注册
from review_runtime.models import Blackboard, Message, RunState
from review_runtime.runtime import context as context_mod
from review_runtime.runtime.observability import bind_run
from review_runtime.runtime.store import ContentStore
from review_runtime.runtime.tools import dispatch


def _state(run_id="run-audit-1"):
    return RunState(run_id=run_id, phase="ACT", max_steps=10, token_budget=1000)


def test_dispatch_denied_writes_audit(tmp_path):
    store = ContentStore(tmp_path / "content.sqlite3")
    with bind_run("run-audit-1", tmp_path):
        result = asyncio.run(dispatch(
            "verifier", "not_a_real_tool", {}, _state(), Blackboard(), store
        ))

    assert result.ok is False
    audit_file = tmp_path / "audit.jsonl"
    assert audit_file.exists()
    records = [json.loads(line) for line in audit_file.read_text(encoding="utf-8").splitlines()]
    assert records[0]["action"] == "tool_dispatch"
    assert records[0]["decision"] == "denied"
    assert records[0]["error_code"] == "NOT_FOUND"
    assert records[0]["run_id"] == "run-audit-1"
    assert records[0]["args_hash"]


def test_dispatch_permission_denied_audits_allowed_roles(tmp_path):
    store = ContentStore(tmp_path / "content.sqlite3")
    with bind_run("run-audit-2", tmp_path):
        # parse_diff 仅允许 orchestrator；用 verifier 触发权限拒绝
        result = asyncio.run(dispatch(
            "verifier", "parse_diff", {"diff": ""}, _state("run-audit-2"),
            Blackboard(), store,
        ))

    assert result.error["code"] == "PERMISSION_DENIED"
    records = [
        json.loads(line)
        for line in (tmp_path / "audit.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    denied = [r for r in records if r["decision"] == "denied"]
    assert denied and denied[0]["reason"] == "role_not_allowed"
    assert "orchestrator" in denied[0]["allowed_roles"]


def test_context_soft_summarize_emits_event(tmp_path, monkeypatch):
    async def fake_summarize(content, step, ref_id, client, on_response=None):
        return f"[summary step={step}] 压缩后 ref_id={ref_id}"

    monkeypatch.setattr(context_mod, "should_summarize", lambda size: True)
    monkeypatch.setattr(context_mod, "_summarize", fake_summarize)

    message = Message(
        role="user",
        content="x" * 500,
        tokens=80,
        kind="observation",
        step=1,
    )
    store = ContentStore(tmp_path / "content.sqlite3")

    with bind_run("run-ctx-1", tmp_path):
        result = asyncio.run(context_mod.apply_budget(
            [message], budget=100, store=store, client=object()
        ))

    assert result[0].ref_id
    context_file = tmp_path / "context.jsonl"
    assert context_file.exists()
    records = [json.loads(line) for line in context_file.read_text(encoding="utf-8").splitlines()]
    assert records[0]["action"] == "soft_summarize"
    assert records[0]["run_id"] == "run-ctx-1"
    assert records[0]["affected"] == 1
    assert records[0]["before_tokens"] == 80


def test_publish_dry_run_writes_audit(tmp_path, monkeypatch):
    from review_runtime.publish.github import main as publish_main

    monkeypatch.chdir(tmp_path)
    (tmp_path / ".review_data").mkdir()
    reports = tmp_path / "reports"
    reports.mkdir()
    (reports / "review.json").write_text(json.dumps({
        "run_id": "run-pub-1",
        "group": "D",
        "findings": [],
        "verdicts": [],
        "conflicts": [],
        "metrics": {},
    }), encoding="utf-8")

    code = publish_main([
        "--report", str(reports / "review.json"),
        "--repo", "owner/demo", "--pr", "3", "--dry-run",
    ])

    assert code == 0
    audit_file = tmp_path / ".review_data" / "audit.jsonl"
    records = [json.loads(line) for line in audit_file.read_text(encoding="utf-8").splitlines()]
    pub = [r for r in records if r["action"] == "github_publish"]
    assert pub and pub[0]["decision"] == "dry_run"
    assert pub[0]["pr"] == 3
    assert pub[0]["run_id"] == "run-pub-1"
