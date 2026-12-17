from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/label_audit.py"
INJECTED = ROOT / "review_runtime/evals/datasets/injected/dataset.yaml"
PILOT = ROOT / "review_runtime/evals/real_pilot/dataset.yaml"


def _run(dataset: Path, output: Path, strict: bool = False) -> subprocess.CompletedProcess:
    args = [
        sys.executable, str(SCRIPT), "--dataset", str(dataset),
        "--output", str(output),
    ]
    if strict:
        args.append("--strict")
    return subprocess.run(
        args, capture_output=True, text=True, encoding="utf-8",
        errors="replace", check=False,
    )


def test_injected_dataset_has_no_label_errors(tmp_path) -> None:
    result = _run(INJECTED, tmp_path)

    assert result.returncode == 0, result.stdout + result.stderr
    audit = json.loads((tmp_path / "label-audit.json").read_text(encoding="utf-8"))
    assert audit["case_count"] == 42
    assert audit["errors"] == []
    assert audit["warnings"] == []


def test_pilot_broad_test_label_is_warned(tmp_path) -> None:
    result = _run(PILOT, tmp_path, strict=True)

    assert result.returncode == 1
    audit = json.loads((tmp_path / "label-audit.json").read_text(encoding="utf-8"))
    assert any("tests/test_cart.py:13-18" in item for item in audit["warnings"])