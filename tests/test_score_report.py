from __future__ import annotations

import json
from pathlib import Path

from review_runtime.evals.metrics import load_cases, score_findings

PILOT = Path(__file__).resolve().parents[1] / "review_runtime/evals/real_pilot"


def test_pilot_report_scores_against_manual_labels() -> None:
    cases, _, is_sample = load_cases(PILOT / "dataset.yaml")
    assert is_sample is False
    assert len(cases) == 1
    report = json.loads((PILOT / "report-b.json").read_text(encoding="utf-8"))

    metrics = score_findings(report["findings"], cases[0]["labels"])

    assert metrics["finding_count"] == 9
    assert metrics["label_count"] == 7
    assert metrics["matched_label_count"] == 5
    assert metrics["valid_finding_count"] == 5
    assert metrics["precision"] == 5 / 9
    assert metrics["recall"] == 5 / 7
    assert metrics["line_accuracy"] == 5 / 9
    assert metrics["false_positive_count"] == 4


def test_negative_case_only_checks_silence() -> None:
    metrics = score_findings([], [], is_negative=True)

    assert metrics["negative_case_accuracy"] == 1.0
    assert metrics["recall"] is None
    assert metrics["precision"] is None