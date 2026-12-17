"""注入缺陷数据集的自校验：标签必须落在 diff 新增行上。"""

from __future__ import annotations

from pathlib import Path

from review_runtime.evals.metrics import load_cases, resolve_diff
from review_runtime.tools.diff import _parse_diff_document

DATASET = (
    Path(__file__).resolve().parents[1]
    / "review_runtime/evals/datasets/injected/dataset.yaml"
)


def _added_lines(diff: str, filename: str) -> set[int]:
    parsed = _parse_diff_document(diff)
    added: set[int] = set()
    for hunk in parsed.hunks:
        if hunk.file == filename:
            added.update(parsed.added_lines.get(hunk.hunk_id, []))
    return added


def test_injected_dataset_shape_and_labels() -> None:
    cases, dataset_path, is_sample = load_cases(DATASET)

    assert is_sample is False
    assert len(cases) == 42
    positives = [case for case in cases if not case["is_negative"]]
    negatives = [case for case in cases if case["is_negative"]]
    assert len(positives) == 32
    assert len(negatives) == 10

    for case in positives:
        diff = resolve_diff(case["diff_path"], dataset_path).read_text(
            encoding="utf-8"
        )
        assert len(case["labels"]) == 1, case["case_id"]
        label = case["labels"][0]
        added = _added_lines(diff, label["file"])
        assert added, case["case_id"]
        assert set(range(label["line_start"], label["line_end"] + 1)) <= added, (
            case["case_id"], label, sorted(added)
        )
        assert label["category"] in {
            "bug", "security", "performance", "style"
        }
        assert label["severity"] in {"blocker", "major", "minor", "nit"}

    for case in negatives:
        assert case["labels"] == []
        diff = resolve_diff(case["diff_path"], dataset_path).read_text(
            encoding="utf-8"
        )
        assert _parse_diff_document(diff).hunks, case["case_id"]


def test_injected_dataset_covers_all_categories() -> None:
    cases, _, _ = load_cases(DATASET)
    categories = {
        label["category"]
        for case in cases
        for label in case["labels"]
    }
    assert categories == {"bug", "security", "performance", "style"}