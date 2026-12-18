import json
import sys
from pathlib import Path

import review_runtime.tools  # noqa: F401
from review_runtime.aggregation.report import (
    apply_precision_filters,
    build_report,
    iou,
    is_duplicate,
    resolve_conflicts,
    write_report,
)
from review_runtime.cli import main
from review_runtime.models import Blackboard, Finding, ReviewReport, RunState, Verdict
from review_runtime.runtime.loop import _run_id


def make_finding(finding_id="finding-a", **overrides):
    values = {
        "id": finding_id,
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
    values.update(overrides)
    return Finding(**values)


def test_precision_filters_drop_style_and_merge_security_duplicate() -> None:
    bug = make_finding("bug", category="bug", severity="major", line_start=10, line_end=10)
    style = make_finding("style", category="style", severity="nit", line_start=10, line_end=10)
    security_dup = make_finding("sec-dup", severity="minor", line_start=10, line_end=10)
    security_keep = make_finding("sec-keep", severity="blocker", line_start=20, line_end=20)
    security_stronger = make_finding(
        "sec-stronger", severity="blocker", line_start=10, line_end=10,
    )

    filtered = apply_precision_filters(
        [bug, style, security_dup, security_keep, security_stronger]
    )

    assert [finding.id for finding in filtered] == ["bug", "sec-keep", "sec-stronger"]


def test_precision_filters_keep_non_overlapping_security() -> None:
    bug = make_finding("bug", category="bug", severity="major", line_start=10, line_end=10)
    security = make_finding("sec", severity="minor", line_start=30, line_end=30)

    assert apply_precision_filters([bug, security]) == [bug, security]


def make_verdict(finding_id="finding-a", status="confirmed", **overrides):
    values = {
        "finding_id": finding_id,
        "status": status,
        "code_exists": status != "refuted",
        "trigger_valid": status != "refuted",
        "fix_safe": status != "refuted",
        "reason": f"{status} evidence",
    }
    values.update(overrides)
    return Verdict(**values)


def test_deterministic_iou_and_duplicate_rules() -> None:
    original = make_finding()
    overlapping = make_finding("finding-b", line_start=4, line_end=5)
    different_category = make_finding("finding-c", category="bug")
    same_rule = make_finding(
        "finding-d", category="bug", line_start=30, line_end=30,
        rule_id="SQL001",
    )
    original = original.model_copy(update={"rule_id": "SQL001"})

    assert iou(original, overlapping) == 0.5
    assert not is_duplicate(original, overlapping)
    assert is_duplicate(original, make_finding("same-range"))
    assert not is_duplicate(original, different_category)
    assert is_duplicate(original, same_rule)


def test_conflicting_verdicts_require_human_and_keep_both_evidence() -> None:
    finding = make_finding()
    confirmed = make_verdict(status="confirmed", reason="代码和触发路径均存在")
    refuted = make_verdict(status="refuted", reason="原始行中不存在该证据")

    findings, conflicts = resolve_conflicts([finding], [confirmed, refuted])

    assert findings == [finding]
    assert len(conflicts) == 1
    conflict = conflicts[0]
    assert conflict["finding_id"] == finding.id
    assert conflict["status"] == "needs_human"
    assert conflict["finding_evidence"] == finding.evidence
    assert [item["reason"] for item in conflict["evidence"]] == [
        "代码和触发路径均存在", "原始行中不存在该证据"
    ]
    assert confirmed.status == "needs_human"
    assert refuted.status == "needs_human"


def test_refuted_finding_is_dropped_and_counted(tmp_path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    finding = make_finding()
    verdict = make_verdict(status="refuted")
    state = RunState(
        run_id="report-refuted", phase="DONE", step=2, used_tokens=25,
        context_peak=100, stop_reason="completed",
    )
    board = Blackboard(findings=[finding], verdicts=[verdict])

    report = build_report(state, board, "D")
    write_report(report, tmp_path / "reports")

    assert report.findings == []
    assert report.metrics["false_positive_intercepted"] == 1.0
    assert all(isinstance(value, float) for value in report.metrics.values())
    saved = json.loads((tmp_path / "reports/report-refuted.json").read_text(encoding="utf-8"))
    assert saved["run_id"] == "report-refuted"
    assert saved["metrics"]["false_positive_intercepted"] == 1.0
    assert (tmp_path / "reports/report-refuted.md").is_file()


def test_report_drops_verdicts_for_deduped_duplicate_findings() -> None:
    first = make_finding("first")
    duplicate = make_finding("second", author_role="bug_hunter")
    state = RunState(run_id="report-dedupe-verdicts", phase="DONE", step=2)
    board = Blackboard(
        findings=[first, duplicate],
        verdicts=[make_verdict("first"), make_verdict("second")],
    )

    report = build_report(state, board, "D")

    assert len(report.findings) == 1
    assert [verdict.finding_id for verdict in report.verdicts] == ["first"]
    assert report.metrics["false_positive_intercepted"] == 0.0


def test_duplicate_conflicts_are_merged_in_report() -> None:
    finding = make_finding()
    state = RunState(run_id="report-conflicts", phase="DONE", step=2)
    duplicate = {
        "kind": "hunk_id_mismatch",
        "finding_id": "unknown",
        "note": "parse_diff 与 list_hunks 的 hunk 编号不一致",
    }
    board = Blackboard(
        findings=[finding],
        verdicts=[make_verdict()],
        conflicts=[dict(duplicate), dict(duplicate)],
    )

    report = build_report(state, board, "D")

    assert len(report.conflicts) == 1
    assert report.conflicts[0]["kind"] == "hunk_id_mismatch"


def test_duplicate_uses_highest_severity_and_low_confidence_becomes_nit() -> None:
    first = make_finding("first", severity="minor", confidence=0.95)
    duplicate = make_finding(
        "second", severity="blocker", confidence=0.90, line_end=4,
        author_role="bug_hunter",
    )
    low_confidence = make_finding(
        "low", file="app/style.py", severity="major", confidence=0.59,
        category="style",
    )

    findings, conflicts = resolve_conflicts(
        [first, duplicate, low_confidence], []
    )

    assert conflicts == []
    assert len(findings) == 2
    assert findings[0].severity == "blocker"
    assert findings[1].severity == "nit"


def test_cli_group_a_uses_packaged_diff_and_replay_without_api_key(
    tmp_path, monkeypatch, capsys
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.setattr(sys, "argv", [
        "review-runtime", "review", "--diff", "evals/fixtures/minimal.diff",
        "--group", "A", "--data-dir", str(tmp_path / "data"),
    ])

    main()

    output = capsys.readouterr().out
    report = json.loads(output)
    assert report["group"] == "A"
    assert report["stop_reason"] == "completed"
    metadata = report["metadata"]
    assert metadata["evaluation_mode"] == "deterministic_replay"
    assert metadata["model"] == "replay"
    assert metadata["prompt_version"]
    assert len(metadata["diff_sha256"]) == 64
    assert "generated_at" in metadata
    assert "git_sha" in metadata
    assert "metadata" not in ReviewReport.model_json_schema()["properties"]
    diff = (Path(__file__).resolve().parents[1]
            / "review_runtime/evals/fixtures/minimal.diff").read_text(encoding="utf-8")
    run_id = _run_id(diff)
    assert report["run_id"] == run_id
    assert json.loads((tmp_path / "reports" / f"{run_id}.json").read_text(encoding="utf-8"))
    assert json.loads((tmp_path / "reports" / "review.json").read_text(encoding="utf-8"))["run_id"] == run_id
    assert (tmp_path / "reports" / "review.md").is_file()


def test_render_markdown_tolerates_unstructured_conflicts(tmp_path, monkeypatch) -> None:
    """模型可以直接往 conflict 键里塞字符串或残缺字典，报告渲染不能因此崩掉。"""
    from review_runtime.aggregation.report import render_markdown

    monkeypatch.chdir(tmp_path)
    state = RunState(
        run_id="report-weird-conflicts", phase="DONE", step=2, used_tokens=10,
        context_peak=50, stop_reason="needs_human",
    )
    board = Blackboard(
        findings=[make_finding()],
        conflicts=["模型直接吐了一个字符串", {"type": "missing_role", "role": "verifier"}],
    )

    report = build_report(state, board, "D")
    text = render_markdown(report)

    assert len(report.conflicts) == 2
    assert "模型直接吐了一个字符串" in text
    assert "missing_role" in text


def test_conflict_entry_normalizes_shape() -> None:
    from review_runtime.runtime.roles import _conflict_entry

    assert _conflict_entry("f-1") == {"finding_id": "f-1"}
    assert _conflict_entry({"type": "missing_role"})["finding_id"] == "missing_role"
    original = {"finding_id": "f-2", "evidence": []}
    assert _conflict_entry(original) == original
