import csv

from review_runtime.evals.faults import SCENARIOS, load_faults, run_all

EXPECTED_KEYS = [
    "binary_or_rename_diff",
    "line_drift",
    "invalid_json_or_schema",
    "static_check_timeout",
    "role_timeout",
    "conflicting_verdicts",
    "repeated_tool_call",
    "context_overflow",
    "sandbox_failure",
    "duplicate_publish",
]


def test_fault_configuration_has_exactly_ten_injections() -> None:
    faults = load_faults()
    assert [fault["fault_key"] for fault in faults] == EXPECTED_KEYS
    assert set(SCENARIOS) == set(EXPECTED_KEYS)
    assert all(fault["injected"] is True for fault in faults)


def test_fault_matrix_all_expected_equals_actual_and_writes_csv(tmp_path) -> None:
    output = tmp_path / "reports" / "faults.csv"
    rows = run_all(output)

    assert len(rows) == 10
    for row in rows:
        assert row["expected"] == row["actual"], row
        assert row["recovery_rate"] == 1.0

    with output.open(encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        saved = list(reader)
    assert reader.fieldnames == [
        "fault_key", "injected", "expected", "actual", "recovery_rate"
    ]
    assert len(saved) == 10
    assert [row["fault_key"] for row in saved] == EXPECTED_KEYS
    assert all(row["injected"] == "true" for row in saved)
    assert all(row["expected"] == row["actual"] for row in saved)
