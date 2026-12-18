from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os
import time
from dataclasses import replace

from pydantic import ValidationError

from review_runtime.aggregation.report import build_report
from review_runtime.config import (
    BACKOFF_S,
    GROUP_CONFIGS,
    MAX_STEPS_PER_ROLE,
    STUCK_WINDOW,
    Config,
)
from review_runtime.llm import LLMClient, LLMRequestError, LLMResponse
from review_runtime.models import (
    Blackboard,
    Message,
    ReviewReport,
    RunState,
    ToolResult,
    TraceEvent,
)
from review_runtime.runtime.context import (
    apply_budget,
    budget_level,
    count_tokens,
    watermark,
)
from review_runtime.runtime.errors import classify, error_result
from review_runtime.runtime.observability import set_run_context
from review_runtime.runtime.provenance import report_metadata
from review_runtime.runtime.store import ContentStore
from review_runtime.runtime.tools import dispatch, schemas_for_role
from review_runtime.runtime.trace import TraceWriter

_REPORT_PREFIX = "review_report:"
_PENDING_PREFIX = "pending_tool:"
_ERROR_PREFIX = "last_error:"
_BUDGET_PREFIX = "budget_level:"
_RECOVERY_PREFIX = "recovery:"
_AWAITING_PREFIX = "awaiting_human:"
_DEGRADED_PREFIX = "degraded:"
_PARSE_FALLBACK = "parse_fallback"
_GATED_TOOLS = frozenset({"post_review_comment", "run_tests"})
_ACTIVE_PHASES = ("PLAN", "ACT", "OBSERVE")


def action_signature(name: str, args: dict) -> str:
    value = f"{name}:{json.dumps(args, sort_keys=True)}"
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:16]


def writes_disabled() -> bool:
    """CI / 无人值守环境的硬开关：任何写工具都直接拒绝，不能靠重跑确认。"""
    return os.getenv("REVIEW_DISABLE_WRITES", "").strip().lower() in {
        "1", "true", "yes", "on",
    }


def pending_confirmation(board: Blackboard) -> dict | None:
    """返回当前等待人工确认的写操作，供 CLI / Dashboard 展示一次性令牌。"""
    awaiting = next((
        decision for decision in board.decisions
        if decision.startswith(_AWAITING_PREFIX)
    ), None)
    if awaiting is None:
        return None
    call = json.loads(awaiting[len(_AWAITING_PREFIX):])
    confirmation_id = call.get("confirmation_id") or action_signature(
        call["name"], call.get("args", {})
    )
    return {
        "confirmation_id": confirmation_id,
        "tool": call["name"],
        "args": call.get("args", {}),
    }


def _pending_tools(board: Blackboard) -> list[dict]:
    return [
        json.loads(decision[len(_PENDING_PREFIX):])
        for decision in board.decisions
        if decision.startswith(_PENDING_PREFIX)
    ]


def _set_pending_tools(board: Blackboard, calls: list[dict]) -> None:
    board.decisions[:] = [
        decision for decision in board.decisions
        if not decision.startswith(_PENDING_PREFIX)
    ]
    board.decisions.extend(
        _PENDING_PREFIX + json.dumps(call, ensure_ascii=False, sort_keys=True)
        for call in calls
    )


def _set_last_error(board: Blackboard, result: ToolResult | None) -> None:
    board.decisions[:] = [
        decision for decision in board.decisions
        if not decision.startswith(_ERROR_PREFIX)
    ]
    if result is not None and result.error is not None:
        board.decisions.append(
            _ERROR_PREFIX
            + json.dumps(result.error, ensure_ascii=False, sort_keys=True)
        )


def _last_error(board: Blackboard) -> dict | None:
    for decision in reversed(board.decisions):
        if decision.startswith(_ERROR_PREFIX):
            return json.loads(decision[len(_ERROR_PREFIX):])
    return None


def _set_report(board: Blackboard, report: ReviewReport) -> None:
    board.decisions[:] = [
        decision for decision in board.decisions
        if not decision.startswith(_REPORT_PREFIX)
    ]
    known_findings = {finding.id for finding in board.findings}
    board.findings.extend(
        finding for finding in report.findings if finding.id not in known_findings
    )
    known_verdicts = {verdict.finding_id for verdict in board.verdicts}
    board.verdicts.extend(
        verdict for verdict in report.verdicts
        if verdict.finding_id not in known_verdicts
    )
    for conflict in report.conflicts:
        if conflict not in board.conflicts:
            board.conflicts.append(conflict)
    board.decisions.append(_REPORT_PREFIX + report.model_dump_json())


def _self_review_round(board: Blackboard) -> int:
    prefix = "self_review:"
    for decision in reversed(board.decisions):
        if decision.startswith(prefix):
            return int(decision[len(prefix):])
    return 0


def _set_self_review_round(board: Blackboard, round_number: int) -> None:
    board.decisions[:] = [
        decision for decision in board.decisions
        if not decision.startswith("self_review:")
    ]
    board.decisions.append(f"self_review:{round_number}")


def _has_report(board: Blackboard) -> bool:
    return any(
        decision == "ReviewReport" or decision.startswith(_REPORT_PREFIX)
        for decision in board.decisions
    )


def _set_budget_level(board: Blackboard, level: str) -> None:
    board.decisions[:] = [
        decision for decision in board.decisions
        if not decision.startswith(_BUDGET_PREFIX)
    ]
    board.decisions.append(_BUDGET_PREFIX + level)


def _recovery_attempts(board: Blackboard, signature: str, code: str) -> int:
    for decision in reversed(board.decisions):
        if not decision.startswith(_RECOVERY_PREFIX):
            continue
        payload = json.loads(decision[len(_RECOVERY_PREFIX):])
        if payload["signature"] == signature and payload["code"] == code:
            return payload["attempts"]
    return 0


def _set_recovery_attempts(board: Blackboard, signature: str, code: str,
                           attempts: int) -> None:
    retained = []
    for decision in board.decisions:
        if decision.startswith(_RECOVERY_PREFIX):
            payload = json.loads(decision[len(_RECOVERY_PREFIX):])
            if payload["signature"] == signature and payload["code"] == code:
                continue
        retained.append(decision)
    retained.append(_RECOVERY_PREFIX + json.dumps({
        "signature": signature,
        "code": code,
        "attempts": attempts,
    }, ensure_ascii=False, sort_keys=True))
    board.decisions[:] = retained


def _mark_degraded(board: Blackboard, name: str) -> None:
    decision = _DEGRADED_PREFIX + name
    if decision not in board.decisions:
        board.decisions.append(decision)


def check_termination(state: RunState, board: Blackboard) -> str | None:
    if _has_report(board) and not _pending_tools(board):
        return "completed"
    latest_error = _last_error(board)
    if latest_error is not None and latest_error["retryable"] is False:
        return "blocked"
    if (
        len(state.recent_actions) >= STUCK_WINDOW
        and len(set(state.recent_actions[-STUCK_WINDOW:])) == 1
    ) or state.consecutive_failures >= STUCK_WINDOW:
        return "stuck"
    overflow = any(
        decision == _BUDGET_PREFIX + "overflow" for decision in board.decisions
    )
    if state.used_tokens >= state.token_budget or overflow:
        return "budget_exceeded"
    if state.step >= state.max_steps:
        return "max_steps"
    return None


def _run_id(diff: str, group: str = "A") -> str:
    digest = hashlib.sha256(diff.encode("utf-8")).hexdigest()[:16]
    run_id = f"review-{digest}"
    return run_id if group == "A" else f"{run_id}-{group.lower()}"


def _build_report(state: RunState, board: Blackboard, group: str,
                  stop_reason: str | None = None) -> ReviewReport:
    report_state = replace(state, stop_reason=stop_reason) if stop_reason else state
    return build_report(report_state, board, group)


def _initial_messages(diff: str, board: Blackboard, resumed: bool) -> list[Message]:
    schema = json.dumps(
        ReviewReport.model_json_schema(), ensure_ascii=False,
        separators=(",", ":"), sort_keys=True,
    )
    instruction = (
        "完成代码评审，按以下顺序推进：\n"
        "1. 先调用 parse_diff 提交 unified diff，拿到 hunk 列表；\n"
        "2. 用 list_hunks 读取 hunk 的具体行内容；\n"
        "3. 当前组不会向黑板写入 finding，因此不要在写出报告前调用 dedupe_findings"
        "（它必然返回 NOT_FOUND），去重由汇总层按 IoU 与 rule_id 确定性完成；\n"
        "4. 不再调用工具时，只输出一个符合下方 ReviewReport JSON Schema 的 JSON 对象。\n"
        "约束：当前角色没有 emit_finding、verify_finding，finding 直接写在报告的 findings 里；"
        "finding.id 使用所属 hunk 的 hunk_id（如 h00）；file 与 line 必须来自真实 hunk；"
        "当前组没有独立 verifier，verdicts 必须为空数组，禁止自行给出 confirmed/refuted 判断；"
        "hunk_id 不是 ref_id，fetch_original 只接受被截断结果里给出的 ref_id；"
        "severity 只能是 blocker、major、minor、nit；category 只能是 bug、security、"
        "performance、style；输出不要用 markdown 代码块，不要附加解释文字。\n"
        f"ReviewReport JSON Schema：{schema}"
    )
    goal = f"评审以下 unified diff：\n{diff}"
    messages = [
        Message("system", instruction, count_tokens(instruction), "instruction",
                pinned=True),
        Message("user", goal, count_tokens(goal), "goal", pinned=True),
    ]
    if resumed:
        restored = json.dumps({
            "hunks": len(board.hunks),
            "findings": [finding.id for finding in board.findings],
            "decisions": board.decisions,
        }, ensure_ascii=False, sort_keys=True)
        messages.append(Message(
            "assistant", restored, count_tokens(restored), "summary", pinned=True
        ))
    return messages


def _append_tool_message(messages: list[Message], result: ToolResult,
                         step: int, tool_call_id: str | None = None) -> None:
    if result.ok:
        content = result.content
    else:
        content = json.dumps(
            {"ok": False, "error": result.error}, ensure_ascii=False, sort_keys=True
        )
    messages.append(Message(
        role="tool",
        content=content,
        tokens=count_tokens(content),
        kind="observation",
        ref_id=result.ref_id,
        step=step,
        tool_call_id=tool_call_id,
    ))


def _parse_report_response(response: LLMResponse) -> ReviewReport | ToolResult:
    try:
        payload = json.loads(response.content or "")
        return ReviewReport.model_validate(payload)
    except (json.JSONDecodeError, ValidationError) as exc:
        return error_result(
            "PARSE_ERROR", str(exc), "按 ReviewReport schema 修正 JSON 后重新输出"
        )


async def _dispatch_with_backoff(role: str, name: str, args: dict,
                                 signature: str, state: RunState,
                                 board: Blackboard,
                                 store: ContentStore) -> ToolResult:
    result = await dispatch(role, name, args, state, board, store)
    if result.ok or result.error is None:
        return result
    code = result.error["code"]
    recovery = classify(code)
    if recovery.strategy != "backoff":
        return result

    for attempt in range(1, recovery.max_attempts + 1):
        await asyncio.sleep(BACKOFF_S[attempt - 1])
        result = await dispatch(role, name, args, state, board, store)
        if result.ok or result.error is None:
            return result
        code = result.error["code"]
        if classify(code).strategy != "backoff":
            return result
        _set_recovery_attempts(board, signature, code, attempt)
    _mark_degraded(board, name)
    return result


def _emit(trace: TraceWriter, state: RunState, *, input_tokens: int,
          output_tokens: int, tool: str | None, args_hash: str | None,
          result_size: int, latency_ms: float, error_code: str | None,
          level: str, context_watermark: float) -> None:
    trace.emit(TraceEvent(
        step=state.step,
        run_id=state.run_id,
        role="orchestrator",
        phase=state.phase,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        tool=tool,
        args_hash=args_hash,
        result_size=result_size,
        latency_ms=latency_ms,
        error_code=error_code,
        budget_level=level,
        context_watermark=context_watermark,
    ))


async def _run_review_impl(diff: str, config: Config, client: LLMClient,
                           trace: TraceWriter, confirm: str | None = None,
                           run_id: str | None = None) -> ReviewReport:
    run_id = run_id or _run_id(diff, config.group)
    set_run_context(run_id, trace.data_dir)
    experiment = GROUP_CONFIGS[config.group]
    group_budget = int(experiment.get("token_budget") or 0)
    token_budget = max(config.token_budget, group_budget)
    if experiment["multi_role"]:
        max_steps = int(experiment.get("max_steps") or MAX_STEPS_PER_ROLE)
    else:
        max_steps = config.max_steps
    resumed = True
    try:
        state, board = trace.resume(run_id)
    except (FileNotFoundError, ValueError):
        resumed = False
        state = RunState(
            run_id=run_id,
            phase="PLAN",
            max_steps=max_steps,
            token_budget=token_budget,
        )
        board = Blackboard()
    state.token_budget = max(state.token_budget, token_budget)
    state.max_steps = max(state.max_steps, max_steps)
    store = ContentStore(trace.data_dir / "content.sqlite3")
    if state.original_diff_ref is None:
        state.original_diff_ref = store.put(diff)
    # 元数据随 checkpoint 持久化；resume 时不能重新生成 generated_at，
    # 否则同一个 run 的两次读取会得到不同报告。
    if not state.metadata:
        state.metadata.update(report_metadata(diff, client, config.group))
    state.metadata["precision_mode"] = config.precision_mode
    state.metadata["test_auditor"] = config.test_auditor
    state.metadata["test_auditor_token_budget"] = config.test_auditor_token_budget
    messages = _initial_messages(diff, board, resumed)
    if experiment["multi_role"]:
        from review_runtime.runtime.roles import reviewer_messages

        role_messages = reviewer_messages("orchestrator", diff)
        if resumed:
            role_messages.append(messages[-1])
        messages = role_messages

    if state.phase in {"DONE", "FAILED"}:
        return _build_report(state, board, config.group)

    confirmed_signature = None
    if state.phase == "NEEDS_HUMAN":
        request = pending_confirmation(board)
        if request is not None and confirm is not None and hmac.compare_digest(
            confirm.strip(), request["confirmation_id"]
        ):
            awaiting = next((
                decision for decision in board.decisions
                if decision.startswith(_AWAITING_PREFIX)
            ), None)
            confirmed_signature = request["confirmation_id"]
            if awaiting is not None:
                board.decisions.remove(awaiting)
            state.phase = "ACT"
            state.step += 1
        elif request is not None:
            # 没有匹配的一次性令牌时不执行、不修改状态，避免「重跑即确认」。
            return _build_report(state, board, config.group, "needs_human")
        else:
            state.phase = "PLAN"
    else:
        state.phase = "PLAN"

    while state.phase in _ACTIVE_PHASES:
        started = time.perf_counter()
        input_tokens = 0
        output_tokens = 0
        tool_name = None
        tool_signature = None
        current_signature = None
        current_result = None
        current_tool_call_id = None

        if state.phase == "PLAN":
            state.step += 1
            if _pending_tools(board):
                state.phase = "ACT"
            else:
                try:
                    response = await client.generate(
                        messages, schemas_for_role("orchestrator")
                    )
                except LLMRequestError as exc:
                    state.stop_reason = "blocked"
                    state.phase = "FAILED"
                    board.decisions.append(
                        "last_error:"
                        + json.dumps({
                            "code": exc.code,
                            "retryable": exc.code not in {"PERMISSION_DENIED"},
                            "message": exc.message,
                        }, ensure_ascii=False, sort_keys=True)
                    )
                    trace.checkpoint(state, board)
                    return _build_report(
                        state, board, config.group, "blocked"
                    )
                trace.record_response(
                    state.run_id, state.step, "orchestrator", response
                )
                input_tokens = response.input_tokens
                output_tokens = response.output_tokens
                state.used_tokens += input_tokens + output_tokens
                content = response.content or json.dumps(
                    {"tool_calls": response.tool_calls}, ensure_ascii=False, sort_keys=True
                )
                messages.append(Message(
                    "assistant", content, count_tokens(content),
                    "plan" if response.tool_calls else "decision", step=state.step,
                    tool_calls=response.tool_calls or None,
                ))
                if response.tool_calls:
                    _set_pending_tools(board, response.tool_calls)
                    state.phase = "ACT"
                else:
                    parsed = _parse_report_response(response)
                    if isinstance(parsed, ReviewReport):
                        round_number = _self_review_round(board)
                        if round_number < int(experiment["self_review_rounds"] or 0):
                            _set_self_review_round(board, round_number + 1)
                            instruction = (
                                f"自我复查第 {round_number + 1}/"
                                f"{experiment['self_review_rounds']} 轮：核对上一份报告中的"
                                "文件、行号、类别和证据；只输出修正后的完整 ReviewReport JSON。"
                            )
                            messages.append(Message(
                                "user", instruction, count_tokens(instruction),
                                "plan", step=state.step,
                            ))
                        else:
                            _set_report(board, parsed)
                    else:
                        current_result = parsed
                        current_signature = action_signature("llm_response", {})
                    state.phase = "OBSERVE"

        if state.phase == "ACT":
            pending = _pending_tools(board)
            call = pending[0]
            _set_pending_tools(board, pending[1:])
            tool_name = call["name"]
            args = call["args"]
            current_tool_call_id = call.get("id")
            tool_signature = action_signature(tool_name, args)
            current_signature = tool_signature
            if tool_name in _GATED_TOOLS and writes_disabled():
                current_result = error_result(
                    "PERMISSION_DENIED",
                    f"写操作 {tool_name!r} 已被 REVIEW_DISABLE_WRITES 禁用",
                    "在无人值守环境保持禁用；人工运行时去掉该环境变量并用 --confirm 确认",
                )
                state.phase = "OBSERVE"
            elif tool_name in _GATED_TOOLS and tool_signature != confirmed_signature:
                _set_pending_tools(board, [call, *pending[1:]])
                board.decisions.append(_AWAITING_PREFIX + json.dumps(
                    {**call, "confirmation_id": tool_signature},
                    ensure_ascii=False, sort_keys=True,
                ))
                state.phase = "NEEDS_HUMAN"
                level = budget_level(messages, state.token_budget)
                _emit(
                    trace, state,
                    input_tokens=input_tokens, output_tokens=output_tokens,
                    tool=tool_name, args_hash=tool_signature, result_size=0,
                    latency_ms=(time.perf_counter() - started) * 1000,
                    error_code=None, level=level,
                    context_watermark=watermark(messages, state.token_budget),
                )
                trace.checkpoint(state, board)
                return _build_report(state, board, config.group, "needs_human")
            else:
                confirmed_signature = None
                current_result = await _dispatch_with_backoff(
                    "orchestrator", tool_name, args, tool_signature,
                    state, board, store,
                )
                state.recent_actions.append(tool_signature)
                state.phase = "OBSERVE"

        if current_result is not None:
            if tool_name is None:
                content = json.dumps(
                    {"ok": False, "error": current_result.error},
                    ensure_ascii=False, sort_keys=True,
                )
                repair = f"上一次响应未通过 ReviewReport 校验，请修正后重新输出：{content}"
                messages.append(Message(
                    role="user", content=repair, tokens=count_tokens(repair),
                    kind="plan", step=state.step,
                ))
            else:
                _append_tool_message(
                    messages, current_result, state.step, current_tool_call_id
                )
            if current_result.ok:
                state.consecutive_failures = 0
                _set_last_error(board, None)
            else:
                state.consecutive_failures += 1
                _set_last_error(board, current_result)
                code = (current_result.error or {}).get("code", "INTERNAL")
                recovery = classify(code)
                if recovery.strategy in {"feed_back", "repair"}:
                    signature = current_signature or ""
                    attempts = _recovery_attempts(board, signature, code) + 1
                    _set_recovery_attempts(board, signature, code, attempts)
                    if recovery.strategy == "repair" and attempts > recovery.max_attempts:
                        if _PARSE_FALLBACK not in board.decisions:
                            board.decisions.append(_PARSE_FALLBACK)
                        _mark_degraded(board, tool_name or "llm_response")
                        _set_last_error(board, None)
                        state.consecutive_failures = 0
                        _set_report(board, _build_report(
                            state, board, config.group, "completed"
                        ))
                    elif recovery.strategy == "feed_back" and attempts > recovery.max_attempts:
                        _mark_degraded(board, tool_name or "llm_response")
        else:
            state.consecutive_failures = 0
            _set_last_error(board, None)

        level = budget_level(messages, state.token_budget)
        current_watermark = watermark(messages, state.token_budget)
        state.context_peak = max(
            state.context_peak, round(current_watermark * state.token_budget)
        )
        _set_budget_level(board, level)
        if experiment["context_budget"]:
            def _record_summary(
                response: LLMResponse, latency_ms: float,
                level: str = level, current_watermark: float = current_watermark,
            ) -> None:
                tokens = response.input_tokens + response.output_tokens
                state.used_tokens += tokens
                trace.record_response(
                    state.run_id, state.step, "summarizer", response
                )
                trace.emit(TraceEvent(
                    step=state.step,
                    run_id=state.run_id,
                    role="summarizer",
                    phase=state.phase,
                    input_tokens=response.input_tokens,
                    output_tokens=response.output_tokens,
                    tool=None,
                    args_hash=None,
                    result_size=0,
                    latency_ms=latency_ms,
                    error_code=None,
                    budget_level=level,
                    context_watermark=current_watermark,
                ))

            messages = await apply_budget(
                messages, state.token_budget, store, client,
                on_response=_record_summary,
            )
        reason = check_termination(state, board)
        if reason is not None:
            state.stop_reason = reason
            state.phase = "DONE" if reason == "completed" else "FAILED"
            if reason == "completed":
                _set_report(board, _build_report(state, board, config.group, reason))
        else:
            state.phase = "PLAN"

        error_code = None
        if level == "overflow":
            error_code = "context_overflow"
        elif current_result is not None and current_result.error is not None:
            error_code = current_result.error["code"]
        _emit(
            trace, state,
            input_tokens=input_tokens, output_tokens=output_tokens,
            tool=tool_name, args_hash=tool_signature,
            result_size=len(current_result.content) if current_result else 0,
            latency_ms=(time.perf_counter() - started) * 1000,
            error_code=error_code, level=level,
            context_watermark=current_watermark,
        )
        trace.checkpoint(state, board)
        if reason is None and experiment["multi_role"] and board.hunks:
            from review_runtime.runtime.roles import run_multi_role

            return await run_multi_role(
                diff, config, client, trace, state, board, store
            )
        if reason is not None:
            return _build_report(state, board, config.group, reason)

    return _build_report(state, board, config.group)


async def run_review(diff: str, config: Config, client: LLMClient,
                     trace: TraceWriter, confirm: str | None = None,
                     run_id: str | None = None) -> ReviewReport:
    """运行评审并附加可追溯元数据；内部实现保持纯报告构造。"""
    report = await _run_review_impl(
        diff, config, client, trace, confirm=confirm, run_id=run_id
    )
    if not report.metadata:
        report.metadata.update(report_metadata(diff, client, config.group))
    return report
