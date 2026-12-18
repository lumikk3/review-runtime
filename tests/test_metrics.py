from pathlib import Path

import pytest

from review_runtime.evals.metrics import (
    DEFAULT_DATASET,
    METRIC_KEYS,
    attach_run_snapshot,
    compute_metrics,
    load_cases,
    load_dataset,
    resolve_diff,
)
from review_runtime.models import (
    Blackboard,
    Finding,
    RunState,
    TraceEvent,
    Verdict,
)


def make_finding(finding_id="hit", **overrides):
    values = {
        "id": finding_id,
        "file": "app/db.py",
        "line_start": 4,
        "line_end": 4,
        "category": "security",
        "severity": "blocker",
        "evidence": "unsafe query",
        "trigger": "untrusted input",
        "suggestion": "use parameters",
        "confidence": 0.95,
        "author_role": "security_auditor",
        "step": 1,
    }
    values.update(overrides)
    return Finding(**values)


def make_event(step, latency, input_tokens, output_tokens, watermark):
    return TraceEvent(
        step=step,
        run_id="metric-run",
        role="orchestrator",
        phase="OBSERVE",
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        tool=None,
        args_hash=None,
        result_size=0,
        latency_ms=latency,
        error_code=None,
        budget_level="normal",
        context_watermark=watermark,
    )


def label(**overrides):
    values = {
        "file": "app/db.py",
        "line_start": 4,
        "line_end": 4,
        "category": "security",
        "severity": "blocker",
    }
    values.update(overrides)
    return values


def test_compute_metrics_uses_trace_snapshot_and_labels() -> None:
    hit = make_finding()
    missed = make_finding("miss", line_start=20, line_end=20)
    events = [
        make_event(1, 10.0, 10, 5, 0.2),
        make_event(2, 20.0, 20, 10, 0.4),
    ]
    state = RunState(
        run_id="metric-run", phase="DONE", token_budget=1000,
        context_peak=400, stop_reason="completed",
    )
    board = Blackboard(
        findings=[hit, missed],
        verdicts=[Verdict(
            finding_id="miss", status="refuted", code_exists=False,
            trigger_valid=False, fix_safe=False, reason="code absent",
        )],
    )
    attach_run_snapshot(events, state, board)

    metrics = compute_metrics(events, [label()])

    assert tuple(metrics) == METRIC_KEYS
    assert all(
        value is None or isinstance(value, (int, float))
        for value in metrics.values()
    )
    assert metrics["recall"] == 1.0
    assert metrics["precision"] == 0.5
    assert metrics["false_positive_rate"] == 0.5
    assert metrics["line_accuracy"] == 0.5
    assert metrics["completion_rate"] == 1.0
    assert metrics["label_count"] == 1
    assert metrics["matched_label_count"] == 1
    assert metrics["finding_count"] == 2
    assert metrics["valid_finding_count"] == 1
    assert metrics["false_positive_count"] == 1
    assert metrics["hallucinated_findings"] == 1.0
    assert metrics["context_peak_tokens"] == 400.0
    assert metrics["cumulative_tokens"] == 45.0
    assert metrics["cost_usd"] == pytest.approx(30 * 0.15 / 1_000_000 + 15 * 0.60 / 1_000_000)
    assert metrics["latency_p95_ms"] == 20.0
    assert metrics["stuck_or_overflow_events"] == 0.0


def test_incomplete_run_excludes_quality_metrics() -> None:
    events = [make_event(1, 10.0, 10, 5, 0.2)]
    state = RunState(
        run_id="metric-run", phase="FAILED", token_budget=1000,
        context_peak=400, stop_reason="budget_exceeded",
    )
    attach_run_snapshot(events, state, Blackboard(findings=[make_finding()]))

    metrics = compute_metrics(events, [label()])

    assert metrics["completion_rate"] == 0.0
    assert metrics["stuck_or_overflow_events"] == 1.0
    assert metrics["finding_count"] == 1
    for key in (
        "recall", "precision", "false_positive_rate",
        "negative_case_accuracy", "line_accuracy", "hallucinated_findings",
    ):
        assert metrics[key] is None


def test_recall_uses_label_coverage_but_line_accuracy_stays_strict() -> None:
    # 模型报得比 label 宽：recall 算命中，但 line_accuracy 仍不通过。
    broad = make_finding(line_start=4, line_end=8)
    events = [make_event(1, 1.0, 0, 0, 0.0)]
    attach_run_snapshot(
        events,
        RunState(run_id="metric-run", phase="DONE", stop_reason="completed"),
        Blackboard(findings=[broad]),
    )

    metrics = compute_metrics(events, [label()])

    assert metrics["recall"] == 1.0
    assert metrics["precision"] == 1.0
    assert metrics["line_accuracy"] == 0.0

    # 多行 label 只覆盖一半也算 recall 命中；precision 只要求有重叠。
    half = make_finding(line_start=4, line_end=5)
    attach_run_snapshot(
        events,
        RunState(run_id="metric-run", phase="DONE", stop_reason="completed"),
        Blackboard(findings=[half]),
    )
    half_metrics = compute_metrics(events, [label(line_start=4, line_end=7)])
    assert half_metrics["recall"] == 1.0
    assert half_metrics["precision"] == 1.0
    assert half_metrics["line_accuracy"] == 1.0

    # 只是相邻、没有行重叠：recall/precision 都不命中。
    nearby = make_finding(line_start=5, line_end=6)
    attach_run_snapshot(
        events,
        RunState(run_id="metric-run", phase="DONE", stop_reason="completed"),
        Blackboard(findings=[nearby]),
    )
    missed = compute_metrics(events, [label()])
    assert missed["recall"] == 0.0
    assert missed["precision"] == 0.0
    assert missed["false_positive_rate"] == 1.0


def test_negative_case_and_zero_denominators_are_deterministic() -> None:
    events = [make_event(1, 1.0, 0, 0, 0.0)]
    attach_run_snapshot(
        events,
        RunState(run_id="metric-run", phase="DONE", stop_reason="completed"),
        Blackboard(findings=[make_finding()]),
    )

    negative = compute_metrics(events, [], is_negative=True)
    empty = compute_metrics([], [])

    assert negative["recall"] is None
    assert negative["negative_case_accuracy"] == 0.0
    assert negative["precision"] == 0.0
    assert negative["false_positive_rate"] == 1.0
    assert negative["line_accuracy"] == 0.0
    assert negative["false_positive_count"] == 1
    assert negative["hallucinated_findings"] is None
    assert tuple(empty) == METRIC_KEYS
    assert empty["recall"] is None
    assert empty["precision"] is None
    assert empty["line_accuracy"] is None
    assert empty["negative_case_accuracy"] is None
    assert empty["false_positive_rate"] is None
    assert empty["completion_rate"] == 0.0
    assert empty["finding_count"] == 0
    assert all(
        value is None or value == 0 or value == 0.0
        for value in empty.values()
    )


def test_builtin_dataset_has_twelve_stratified_cases_with_added_line_labels() -> None:
    cases, dataset_path, is_sample = load_cases(DEFAULT_DATASET)

    assert len(cases) == 12
    assert dataset_path == DEFAULT_DATASET
    assert is_sample is True
    assert sum(len(case["labels"]) for case in cases) == 9
    assert sum(case["is_negative"] for case in cases) == 3
    assert {
        label["category"] for case in cases for label in case["labels"]
    } == {"bug", "security", "performance", "style"}

    from review_runtime.tools.diff import _parse_diff_document

    for case in cases:
        diff = resolve_diff(case["diff_path"], dataset_path).read_text(encoding="utf-8")
        parsed = _parse_diff_document(diff)
        for label_value in case["labels"]:
            assert any(
                hunk.file == label_value["file"]
                and label_value["line_start"] in parsed.added_lines[hunk.hunk_id]
                and label_value["line_end"] in parsed.added_lines[hunk.hunk_id]
                for hunk in parsed.hunks
            ), case["case_id"]


def test_external_empty_template_falls_back_to_exactly_three_sample_cases(
    tmp_path: Path,
) -> None:
    empty = tmp_path / "dataset.yaml"
    empty.write_text("cases: []\n", encoding="utf-8")

    cases, dataset_path, is_sample = load_cases(empty)

    assert len(cases) == 3
    assert [case["case_id"] for case in cases] == [
        "minimal-security", "items-empty", "safe-parameterized",
    ]
    assert dataset_path.name == "sample.yaml"
    assert is_sample is True


def test_dataset_schema_rejects_invalid_label(tmp_path: Path) -> None:
    diff = tmp_path / "case.diff"
    diff.write_text("--- a/a.py\n+++ b/a.py\n", encoding="utf-8")
    dataset = tmp_path / "dataset.yaml"
    dataset.write_text(
        "cases:\n"
        "  - case_id: bad\n"
        "    diff_path: case.diff\n"
        "    labels:\n"
        "      - file: a.py\n"
        "        line_start: 2\n"
        "        line_end: 1\n"
        "        category: unknown\n"
        "        severity: major\n"
        "    is_negative: false\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="不合法"):
        load_dataset(dataset)
