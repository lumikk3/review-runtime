import json
from pathlib import Path

from scripts.demo_real import _pick, _real_runs


def _report(path: Path, run_id: str, *, mode: str = "live_labeled",
            stopped: str = "completed", finding: dict | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "run_id": run_id,
        "group": "Dprecision",
        "stop_reason": stopped,
        "findings": [finding] if finding else [],
        "metadata": {"evaluation_mode": mode, "model": "m"},
    }), encoding="utf-8")


def test_demo_real_prefers_test_auditor_hit(tmp_path: Path) -> None:
    root = tmp_path
    _report(root / "reports/eval-a/reports/r1.json", "r1",
            finding={"author_role": "bug_hunter"})
    _report(
        root / "reports/eval-b/reports/r2.json", "r2",
        finding={"author_role": "test_auditor", "rule_id": "test-param-redundant"},
    )
    runs = _real_runs(root)
    assert len(runs) == 2
    assert _pick(runs, None)["run_id"] == "r2"


def test_demo_real_ignores_replay_and_failed_runs(tmp_path: Path) -> None:
    root = tmp_path
    _report(root / "reports/eval-a/reports/r1.json", "r1", mode="deterministic_replay")
    _report(root / "reports/eval-b/reports/r2.json", "r2", stopped="parse_error")
    assert _real_runs(root) == []


def test_demo_real_finds_committed_example_artifact(tmp_path: Path) -> None:
    root = tmp_path
    _report(
        root / "examples/real-pr-run/reports/r3.json", "r3",
        finding={"author_role": "test_auditor", "rule_id": "test-param-redundant"},
    )
    runs = _real_runs(root)
    assert len(runs) == 1
    assert runs[0]["dashboard_root"] == root / "examples/real-pr-run"
    assert _pick(runs, None)["run_id"] == "r3"
