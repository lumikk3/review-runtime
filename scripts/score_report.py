"""对已落盘的 report JSON 直接按人工标签打分。

trace 只记录过程，report 才是最终结果；拿 board 原始 findings 算指标会高估
误报。这个脚本不依赖 trace，适合给真实模型跑出来的报告补算指标。
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from review_runtime.evals.metrics import load_cases, resolve_diff, score_findings
from review_runtime.runtime.loop import _run_id


def _load_report(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"报告顶层必须是对象：{path}")
    findings = payload.get("findings")
    if not isinstance(findings, list):
        raise ValueError(f"报告缺少 findings 列表：{path}")
    for index, finding in enumerate(findings):
        required = {"file", "line_start", "line_end", "category"}
        if not isinstance(finding, dict) or not required <= set(finding):
            raise ValueError(f"{path} 第 {index} 条 finding 缺少字段 {sorted(required)}")
        starts, ends = finding["line_start"], finding["line_end"]
        if not isinstance(starts, int) or not isinstance(ends, int) or starts < 1 or ends < starts:
            raise ValueError(f"{path} 第 {index} 条 finding 行号区间不合法")
        if not isinstance(finding["file"], str) or not finding["file"].strip():
            raise ValueError(f"{path} 第 {index} 条 finding 缺少文件名")
    return payload


def _report_files(path: str | Path) -> list[Path]:
    source = Path(path)
    if source.is_dir():
        files = sorted(source.glob("*.json"))
        if not files:
            raise FileNotFoundError(f"目录里没有 JSON 报告：{source}")
        return files
    if not source.is_file():
        raise FileNotFoundError(f"找不到报告：{source}")
    return [source]


def _pick_case(cases: list[dict], case_id: str | None) -> dict:
    if case_id:
        for case in cases:
            if case["case_id"] == case_id:
                return case
        raise ValueError(f"数据集中没有 case_id={case_id!r}")
    if len(cases) != 1:
        raise ValueError("数据集包含多个 case，请用 --case-id 指定报告对应的 case")
    return cases[0]


def _score_one(
    report_path: Path,
    case: dict,
    dataset_path: Path,
    check_run_id: bool,
) -> dict[str, Any]:
    report = _load_report(report_path)
    run_id = report.get("run_id")
    group = report.get("group", "A")
    if check_run_id:
        if not isinstance(run_id, str) or not run_id:
            raise ValueError(f"报告缺少 run_id，无法校验与 diff 的配对：{report_path}")
        diff = resolve_diff(case["diff_path"], dataset_path).read_text(encoding="utf-8")
        expected = _run_id(diff, group)
        if run_id != expected:
            raise ValueError(
                f"报告 {run_id!r} 与数据集 diff + 组 {group} 计算出的 {expected!r} 不一致；"
                "请确认报告和 diff 是同一组输入，或显式传 --skip-run-id-check"
            )
    return {
        "report": str(report_path),
        "run_id": run_id,
        "group": group,
        "case_id": case["case_id"],
        "metadata": report.get("metadata", {}),
        "metrics": score_findings(
            report["findings"],
            case["labels"],
            bool(case.get("is_negative", len(case["labels"]) == 0)),
        ),
    }


def _markdown(result: dict[str, Any]) -> str:
    lines = [
        f"> {result['warning']}",
        "",
    ]
    metadata = result["runs"][0].get("metadata") or {}
    if metadata:
        lines.extend([
            "- model: `{}`".format(metadata.get("model") or "unknown"),
            "- prompt: `{}`".format(metadata.get("prompt_version") or "unknown"),
            "- git: `{}`".format(str(metadata.get("git_sha") or "unknown")[:12]),
            "- mode: `{}`".format(metadata.get("evaluation_mode") or "unknown"),
            "",
        ])
    else:
        lines.extend(["- provenance: 报告没有 metadata（legacy）", ""])
    lines.extend([
        "| case | group | findings | labels | matched | precision | recall | line accuracy | FP |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ])
    for run in result["runs"]:
        m = run["metrics"]
        lines.append(
            "| {case} | {group} | {findings} | {labels} | {matched} | {precision} | "
            "{recall} | {line} | {fp} |".format(
                case=run["case_id"],
                group=run["group"],
                findings=m["finding_count"],
                labels=m["label_count"],
                matched=m["matched_label_count"],
                precision=_pct(m["precision"]),
                recall=_pct(m["recall"]),
                line=_pct(m["line_accuracy"]),
                fp=m["false_positive_count"],
            )
        )
    lines.append("")
    lines.append(
        "指标按文件 + 类别匹配：recall 要求覆盖至少一半 label 行，precision 要求至少一行重叠，"
        "line accuracy 要求 finding 完整落入 label。"
    )
    return "\n".join(lines) + "\n"


def _pct(value: Any) -> str:
    if value is None:
        return "n/a"
    return f"{float(value) * 100:.1f}%"


def main() -> None:
    parser = argparse.ArgumentParser(description="按人工标签给 report JSON 打分")
    parser.add_argument("--report", required=True, help="报告 JSON 或目录")
    parser.add_argument("--dataset", required=True, help="带 labels 的数据集 YAML")
    parser.add_argument("--case-id", help="数据集含多个 case 时指定报告对应的 case")
    parser.add_argument("--output", help="输出目录，写入 report-scores.json/.md")
    parser.add_argument(
        "--skip-run-id-check",
        action="store_true",
        help="不校验 report.run_id 与 diff + group 是否一致（默认校验）",
    )
    parser.add_argument("--markdown", action="store_true", help="额外打印 Markdown 表格")
    args = parser.parse_args()

    cases, dataset_path, _ = load_cases(args.dataset)
    case = _pick_case(cases, args.case_id)
    runs = [
        _score_one(path, case, dataset_path, not args.skip_run_id_check)
        for path in _report_files(args.report)
    ]
    result = {
        "warning": (
            "报告级评分，不是统计评测；标签需人工复核，单条结果不能外推为模型效果。"
        ),
        "dataset": str(dataset_path),
        "metric_schema_version": 2,
        "runs": runs,
    }
    text = json.dumps(result, ensure_ascii=False, indent=2)
    if args.output:
        output = Path(args.output)
        output.mkdir(parents=True, exist_ok=True)
        (output / "report-scores.json").write_text(text + "\n", encoding="utf-8")
        (output / "report-scores.md").write_text(_markdown(result), encoding="utf-8")
    print(text)
    if args.markdown:
        print(_markdown(result))


if __name__ == "__main__":
    main()