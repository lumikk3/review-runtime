"""生成 MCP/A2A 协议演示数据（离线、不调用真实模型）。

MCP 段真实走 JSON-RPC 分发（initialize/tools/list/写工具门禁）；
A2A 段走完整任务状态机，但用一份已有 ReviewReport 作为评审结果回放，
避免在演示时依赖 API key 与网络。

用法：
    py -3.12 -m review_runtime.dashboard.demo_protocol \
        --report E:\\review-playground\\reports\\review.json
"""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
from typing import Any

from review_runtime import a2a, mcp_server
from review_runtime.models import ReviewReport

DEMO_DIFF = """\
--- a/app/cart.py
+++ b/app/cart.py
@@ -1,3 +1,4 @@
 def first_item(items):
-    return items[0]
+    return items[0] if items else None
"""


def _demo_message(diff: str) -> dict[str, Any]:
    return {
        "kind": "message",
        "role": "user",
        "messageId": "demo-message-0001",
        "parts": [{"kind": "text", "text": diff}],
        "metadata": {"group": "D"},
    }


async def _run_mcp(data_dir: Path) -> None:
    session = mcp_server.build_session("orchestrator", False, data_dir)
    messages = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize",
         "params": {"protocolVersion": "2024-11-05"}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        # 未以 --allow-write 启动：应被写门禁拒绝并记录审计/协议事件
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
         "params": {"name": "post_review_comment", "arguments": {}}},
    ]
    for message in messages:
        await mcp_server.handle_message(message, session)


async def _run_a2a(data_dir: Path, report_path: Path | None) -> str:
    diff = DEMO_DIFF
    run_id = a2a._run_id(diff, "D")

    if report_path and report_path.is_file():
        try:
            payload = json.loads(report_path.read_text(encoding="utf-8"))
            payload["run_id"] = run_id
            payload["group"] = "D"
            report = ReviewReport.model_validate(payload)
        except Exception as exc:  # 旧报告结构不兼容时不阻断协议演示
            print(f"[warn] 报告回放失败，改用空报告：{type(exc).__name__}: {exc}")
            report = None
    else:
        report = None

    if report is None:
        report = ReviewReport(
            run_id=run_id,
            group="D",
            findings=[],
            verdicts=[],
            conflicts=[],
            stop_reason="completed",
            metrics={"steps": 1.0, "cumulative_tokens": 0.0},
        )

    async def fake_run_review(diff_text, config, client, trace):  # noqa: ANN001
        return report

    a2a.create_client = lambda *args, **kwargs: object()  # type: ignore[assignment]
    a2a.run_review = fake_run_review  # type: ignore[assignment]

    task = await a2a.message_send(
        {"message": _demo_message(diff)}, data_dir=str(data_dir)
    )
    return task["id"]


def main() -> None:
    parser = argparse.ArgumentParser(description="生成 MCP/A2A 离线演示记录")
    parser.add_argument(
        "--data-dir", default=".review_data/protocol_demo",
        help="输出目录（默认 .review_data/protocol_demo）",
    )
    parser.add_argument("--report", default=None,
                        help="可选：回放的 review.json；缺省使用空报告")
    args = parser.parse_args()

    data_dir = Path(args.data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    report_path = Path(args.report) if args.report else None

    asyncio.run(_run_mcp(data_dir))
    task_id = asyncio.run(_run_a2a(data_dir, report_path))

    print(f"MCP/A2A 演示数据已写入：{data_dir}")
    print(f"A2A task：{task_id}")
    print("重新导出 bundle 后，在控制台「MCP / A2A 对话」查看。")


if __name__ == "__main__":
    main()
