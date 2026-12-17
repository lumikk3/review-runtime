"""校验真实 PR 数据集：标签行号、重复、负例和 diff 是否自洽。

它不判断标签“对不对”，只检查标签是否落在 diff 新增行、是否有明显重复/过宽，
并输出 dataset sha256，便于在评测前冻结数据。
"""

from __future__ import annotations

import argparse
import hashlib
import itertools
import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from review_runtime.evals.metrics import load_cases, resolve_diff
from review_runtime.tools.diff import _parse_diff_document


def _added_lines_by_file(diff: str) -> dict[str, set[int]]:
    parsed = _parse_diff_document(diff)
    result: dict[str, set[int]] = defaultdict(set)
    for hunk in parsed.hunks:
        result[hunk.file].update(parsed.added_lines.get(hunk.hunk_id, []))
    return dict(result)


def audit(dataset: str | Path) -> dict[str, Any]:
    cases, dataset_path, is_sample = load_cases(dataset)
    errors: list[str] = []
    warnings: list[str] = []
    case_reports = []

    for case in cases:
        case_id = case["case_id"]
        diff = resolve_diff(case["diff_path"], dataset_path).read_text(encoding="utf-8")
        added = _added_lines_by_file(diff)
        labels = case["labels"]
        if case["is_negative"] and labels:
            errors.append(f"{case_id}: 负例不应有 labels")
        if not case["is_negative"] and not labels:
            warnings.append(f"{case_id}: 正例没有 labels，是否为负例？")

        seen: Counter[tuple[str, int, int, str]] = Counter()
        for label in labels:
            key = (
                label["file"], label["line_start"], label["line_end"],
                label["category"],
            )
            seen[key] += 1
            file_added = added.get(label["file"], set())
            if not file_added:
                errors.append(
                    f"{case_id}: label 文件 {label['file']} 不在 diff 中"
                )
                continue
            range_lines = set(range(label["line_start"], label["line_end"] + 1))
            overlap = range_lines & file_added
            if not overlap:
                errors.append(
                    f"{case_id}: {label['file']}:{label['line_start']}-"
                    f"{label['line_end']} 没有任何新增行"
                )
            elif len(range_lines) > 3 and len(overlap) < len(range_lines):
                warnings.append(
                    f"{case_id}: {label['file']}:{label['line_start']}-"
                    f"{label['line_end']} 跨度 {len(range_lines)} 行，"
                    f"其中只有 {len(overlap)} 行是新增行；考虑拆细标签"
                )
        for key, count in seen.items():
            if count > 1:
                errors.append(f"{case_id}: 重复 label {key} x{count}")

        # 同一文件同一类别重叠标签，可能是拆分不彻底；只告警，不阻断。
        by_file_category: dict[tuple[str, str], list[tuple[int, int]]] = defaultdict(list)
        for label in labels:
            by_file_category[(label["file"], label["category"])].append(
                (label["line_start"], label["line_end"])
            )
        for (file, category), ranges in by_file_category.items():
            ranges.sort()
            for left, right in itertools.pairwise(ranges):
                if right[0] <= left[1]:
                    warnings.append(
                        f"{case_id}: {file} 的 {category} 标签有重叠区间 "
                        f"{left[0]}-{left[1]} 与 {right[0]}-{right[1]}"
                    )

        case_reports.append({
            "case_id": case_id,
            "diff_sha256": hashlib.sha256(diff.encode("utf-8")).hexdigest(),
            "labels": len(labels),
            "files": sorted(added),
        })

    dataset_bytes = dataset_path.read_bytes()
    return {
        "dataset": str(dataset_path),
        "dataset_sha256": hashlib.sha256(dataset_bytes).hexdigest(),
        "is_sample": is_sample,
        "case_count": len(cases),
        "label_count": sum(len(case["labels"]) for case in cases),
        "errors": errors,
        "warnings": warnings,
        "cases": case_reports,
    }


def _markdown(result: dict[str, Any]) -> str:
    lines = [
        "# 标签审计",
        "",
        f"- dataset: `{result['dataset']}`",
        f"- dataset sha256: `{result['dataset_sha256']}`",
        f"- cases: {result['case_count']}",
        f"- labels: {result['label_count']}",
        f"- errors: {len(result['errors'])}",
        f"- warnings: {len(result['warnings'])}",
        "",
    ]
    if result["errors"]:
        lines.extend(["## Errors", ""])
        lines.extend(f"- {item}" for item in result["errors"])
        lines.append("")
    if result["warnings"]:
        lines.extend(["## Warnings", ""])
        lines.extend(f"- {item}" for item in result["warnings"])
        lines.append("")
    if not result["errors"] and not result["warnings"]:
        lines.append("没有发现标签问题。")
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description="校验真实 PR 数据集标签")
    parser.add_argument("--dataset", required=True)
    parser.add_argument("--output", help="输出目录；默认写到数据集所在目录")
    parser.add_argument("--strict", action="store_true", help="把 warning 也视为失败")
    args = parser.parse_args()

    result = audit(args.dataset)
    output = Path(args.output) if args.output else Path(result["dataset"]).parent
    output.mkdir(parents=True, exist_ok=True)
    (output / "label-audit.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8", newline="\n",
    )
    (output / "label-audit.md").write_text(
        _markdown(result), encoding="utf-8", newline="\n"
    )
    print(_markdown(result))
    failed = bool(result["errors"]) or (args.strict and bool(result["warnings"]))
    raise SystemExit(1 if failed else 0)


if __name__ == "__main__":
    main()