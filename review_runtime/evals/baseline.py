"""单 prompt one-shot baseline：同模型、同 diff、无工具、无多角色、无预算。

它存在的目的不是「更好」，而是给多组实验一个可比较的下界。
解析失败按失败计入，不自动修补成看起来更好的报告。
"""

from __future__ import annotations

import hashlib
import json
import re
import time

from review_runtime.aggregation.report import build_report
from review_runtime.llm import LLMClient
from review_runtime.models import (
    Blackboard,
    Message,
    ReviewReport,
    RunState,
    TraceEvent,
)
from review_runtime.runtime.context import count_tokens
from review_runtime.runtime.trace import TraceWriter

GROUP = "oneshot"
_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)


def oneshot_run_id(diff: str, suffix: str = "") -> str:
    digest = hashlib.sha256(diff.encode("utf-8")).hexdigest()[:16]
    return f"oneshot-{digest}{suffix}"


def _instruction() -> str:
    schema = json.dumps(
        ReviewReport.model_json_schema(), ensure_ascii=False,
        separators=(",", ":"), sort_keys=True,
    )
    return (
        "你是代码评审者。阅读下面的 unified diff，直接输出一个符合 ReviewReport "
        "JSON Schema 的 JSON 对象。你没有工具，不能读取仓库，也不能请求澄清。"
        "只报告有明确代码证据的问题；没有问题时 findings 输出空数组。"
        "severity 只能是 blocker、major、minor、nit；category 只能是 bug、"
        "security、performance、style。不要输出 markdown 代码块或解释文字。"
        f"ReviewReport JSON Schema：{schema}"
    )


def _extract_json(content: str | None) -> str:
    text = (content or "").strip()
    text = _FENCE.sub("", text).strip()
    start = text.find("{")
    end = text.rfind("}")
    return text[start:end + 1] if start != -1 and end > start else text


async def run_oneshot(diff: str, client: LLMClient, trace: TraceWriter,
                      run_id: str | None = None,
                      token_budget: int = 32_000) -> ReviewReport:
    run_id = run_id or oneshot_run_id(diff)
    state = RunState(run_id=run_id, phase="DONE", step=1,
                     token_budget=token_budget)
    board = Blackboard()
    instruction = _instruction()
    messages = [
        Message("system", instruction, count_tokens(instruction),
                "instruction", pinned=True),
        Message("user", f"评审以下 unified diff：\n{diff}",
                count_tokens(diff), "goal", pinned=True),
    ]
    started = time.perf_counter()
    error_code = None
    input_tokens = 0
    output_tokens = 0
    content = ""
    report: ReviewReport
    try:
        response = await client.generate(messages, [])
        trace.record_response(run_id, 1, GROUP, response)
        input_tokens = response.input_tokens
        output_tokens = response.output_tokens
        state.used_tokens = input_tokens + output_tokens
        state.context_peak = input_tokens
        content = response.content or ""
        parsed = ReviewReport.model_validate_json(_extract_json(content))
        board.findings = list(parsed.findings)
        board.verdicts = list(parsed.verdicts)
        board.conflicts = list(parsed.conflicts)
        board.decisions.append("ReviewReport")
        state.stop_reason = "completed"
        state.phase = "DONE"
        parse_ok = 1.0
    except Exception as exc:
        error_code = "PARSE_ERROR" if content else "INTERNAL"
        state.stop_reason = "parse_error" if content else "blocked"
        state.phase = "FAILED"
        parse_ok = 0.0
        board.decisions.append(
            "oneshot_error:" + f"{type(exc).__name__}: {exc}"[:500]
        )

    report = build_report(state, board, GROUP)
    report.metrics["parse_ok"] = parse_ok
    trace.emit(TraceEvent(
        step=1,
        run_id=run_id,
        role=GROUP,
        phase=state.phase,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        tool=None,
        args_hash=None,
        result_size=len(content),
        latency_ms=(time.perf_counter() - started) * 1000,
        error_code=error_code,
        budget_level="normal",
        context_watermark=(
            input_tokens / token_budget if token_budget else 0.0
        ),
    ))
    trace.checkpoint(state, board)
    return report