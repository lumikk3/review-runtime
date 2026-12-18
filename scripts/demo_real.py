"""用本地真实评测结果启动 Dashboard 演示。

它不产生新的模型调用，只从 `reports/eval-*/reports/*.json` 或
`examples/*/reports/*.json` 里挑一条 `live` / `live_labeled` 且已完成的运行，
打印深链并启动只读控制台。
没有真实结果时明确报错，不拿回放冒充。
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import webbrowser
from pathlib import Path
from typing import Any


def _real_runs(root: Path) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    paths = [
        (path, root)
        for path in root.glob("reports/eval-*/reports/*.json")
    ]
    paths.extend(
        (path, example)
        for example in root.glob("examples/*")
        for path in example.glob("reports/*.json")
    )
    for path, dashboard_root in sorted(paths):
        try:
            report = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        metadata = report.get("metadata") or {}
        if metadata.get("evaluation_mode") not in {"live", "live_labeled"}:
            continue
        if report.get("stop_reason") != "completed":
            continue
        run_id = report.get("run_id")
        if not isinstance(run_id, str) or not run_id:
            continue
        findings = report.get("findings") or []
        candidates.append({
            "run_id": run_id,
            "group": report.get("group"),
            "report": path,
            "dashboard_root": dashboard_root,
            "findings": len(findings),
            "model": metadata.get("model"),
            "prompt_version": metadata.get("prompt_version"),
            "test_auditor": bool(metadata.get("test_auditor")),
            "test_auditor_findings": sum(
                1 for finding in findings
                if finding.get("author_role") == "test_auditor"
            ),
            "test_auditor_hit": any(
                finding.get("author_role") == "test_auditor"
                and finding.get("rule_id") == "test-param-redundant"
                for finding in findings
            ),
        })
    return candidates


def _pick(runs: list[dict[str, Any]], run_id: str | None) -> dict[str, Any]:
    if run_id:
        for run in runs:
            if run["run_id"] == run_id:
                return run
        raise SystemExit(f"找不到真实运行：{run_id}")
    preferred = [run for run in runs if run["test_auditor_hit"]]
    if not preferred:
        preferred = [run for run in runs if run["test_auditor_findings"]]
    return (preferred or [run for run in runs if run["findings"]] or runs)[0]


def main() -> None:
    parser = argparse.ArgumentParser(description="用真实评测结果启动 Dashboard Demo")
    parser.add_argument("--root", default=".", help="项目根目录")
    parser.add_argument("--run", help="指定 run_id；默认挑一条 Dprecision 真实运行")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--list", action="store_true", help="只列出可用的真实运行")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    root = Path(args.root).resolve()
    runs = _real_runs(root)
    if not runs:
        raise SystemExit(
            "没有找到 live/live_labeled 且完成的报告。先跑：\n"
            "  python scripts/evaluate.py --dataset reports/datasets/formal-v2/dataset.yaml "
            "--groups D,Dprecision --baseline --repeats 1"
        )
    if args.list:
        for run in runs:
            print(
                f"{run['run_id']}  group={run['group']} findings={run['findings']} "
                f"test_auditor={run['test_auditor_findings']}  {run['report']} "
                f"(root={run['dashboard_root']})"
            )
        return
    selected = _pick(runs, args.run)
    url = (
        f"http://{args.host}:{args.port}/"
        f"?run={selected['run_id']}&tab=findings"
    )
    print("真实运行（不是回放）：")
    for key in ("run_id", "group", "model", "prompt_version", "findings", "report"):
        print(f"  {key}: {selected[key]}")
    print(f"  dashboard root: {selected['dashboard_root']}")
    print(f"\nDashboard: {url}")
    command = [
        sys.executable, "-m", "review_runtime.dashboard", "serve",
        "--root", str(selected["dashboard_root"]), "--host", args.host,
        "--port", str(args.port),
        "--no-open",
    ]
    process = subprocess.Popen(command)
    if not args.no_browser:
        webbrowser.open(url)
    try:
        process.wait()
    except KeyboardInterrupt:
        process.terminate()
        process.wait(timeout=10)


if __name__ == "__main__":
    main()