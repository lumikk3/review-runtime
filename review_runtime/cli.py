from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import sys
from dataclasses import asdict
from pathlib import Path

import review_runtime.tools  # noqa: F401
from review_runtime.aggregation.report import build_report, write_report
from review_runtime.config import config_for_group
from review_runtime.llm import create_client
from review_runtime.runtime.loop import (
    _run_id,
    pending_confirmation,
    run_review,
)
from review_runtime.runtime.trace import TraceWriter


def _diff_path(value: str) -> Path:
    path = Path(value)
    if path.exists():
        return path
    packaged = Path(__file__).resolve().parent / path
    if packaged.exists():
        return packaged
    raise FileNotFoundError(f"找不到 diff 文件：{value}")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="review-runtime")
    commands = parser.add_subparsers(dest="command", required=True)

    review = commands.add_parser("review", help="运行一次代码评审")
    review.add_argument("--diff", required=True)
    review.add_argument("--group", choices=("A", "B", "C", "D", "Dprime", "Dprecision"), default="A")
    review.add_argument(
        "--confirm", metavar="TOKEN",
        help="确认一次待人工审批的写操作；TOKEN 来自上次运行输出的一次性令牌",
    )
    review.add_argument("--data-dir")

    replay = commands.add_parser("replay", help="读取指定运行的回放事件")
    replay.add_argument("--run-id", required=True)
    replay.add_argument("--data-dir")

    report = commands.add_parser("report", help="从 trace 检查点重建报告")
    report.add_argument("--run-id", required=True)
    report.add_argument("--group", choices=("A", "B", "C", "D", "Dprime", "Dprecision"), default="A")
    report.add_argument("--data-dir")
    return parser


def main() -> None:
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    args = _parser().parse_args()
    trace = TraceWriter(data_dir=args.data_dir)
    if args.command == "review":
        diff = _diff_path(args.diff).read_text(encoding="utf-8")
        run_id = _run_id(diff, args.group)
        client = create_client(run_id, data_dir=trace.data_dir)
        config = config_for_group(
            args.group, live=bool(os.getenv("LLM_API_KEY", "").strip())
        )
        report = asyncio.run(
            run_review(diff, config, client, trace, confirm=args.confirm)
        )
        output = write_report(report, Path("reports"))
        shutil.copyfile(output / f"{run_id}.json", output / "review.json")
        shutil.copyfile(output / f"{run_id}.md", output / "review.md")
        if report.stop_reason == "needs_human":
            state, board = trace.resume(run_id)
            request = pending_confirmation(board)
            if request is not None:
                print(
                    "写操作待确认："
                    f"{request['tool']} args={json.dumps(request['args'], ensure_ascii=False, sort_keys=True)}\n"
                    f"确认令牌：{request['confirmation_id']}\n"
                    "确认后重跑：--confirm <TOKEN>；无人值守环境请设置 "
                    "REVIEW_DISABLE_WRITES=1。",
                    file=sys.stderr,
                )
        print(report.model_dump_json(indent=2))
        return
    if args.command == "replay":
        events = [asdict(event) for event in trace.events(args.run_id)]
        print(json.dumps(events, ensure_ascii=False, indent=2))
        return
    state, board = trace.resume(args.run_id)
    report = build_report(state, board, args.group)
    print(report.model_dump_json(indent=2))


if __name__ == "__main__":
    main()
