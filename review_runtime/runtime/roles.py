from __future__ import annotations

import asyncio
import hashlib
import json
import os
import shutil
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel

from review_runtime.config import CONCURRENCY, GROUP_CONFIGS, Config
from review_runtime.llm import LLMClient, LLMRequestError, OpenAICompatibleClient
from review_runtime.models import (
    Blackboard,
    Fact,
    Finding,
    Kind,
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
from review_runtime.runtime.errors import classify
from review_runtime.runtime.store import ContentStore
from review_runtime.runtime.tools import dispatch, schemas_for_role
from review_runtime.runtime.trace import TraceWriter


@dataclass(frozen=True)
class RoleSpec:
    name: str
    prompt_path: str
    allowed_tools: frozenset[str]
    max_steps: int


ROLE_SPECS: dict[str, RoleSpec] = {
    "orchestrator": RoleSpec(
        "orchestrator", "roles/orchestrator.md",
        frozenset({
            "parse_diff", "list_hunks", "fetch_original", "dedupe_findings",
            "generate_test", "run_tests", "post_review_comment",
        }), 8,
    ),
    "bug_hunter": RoleSpec(
        "bug_hunter", "roles/bug_hunter.md",
        frozenset({
            "list_hunks", "read_file_context", "run_static_check", "emit_finding",
        }), 8,
    ),
    "security_auditor": RoleSpec(
        "security_auditor", "roles/security_auditor.md",
        frozenset({
            "list_hunks", "read_file_context", "run_static_check",
            "get_team_rules", "emit_finding",
        }), 8,
    ),
    "style_perf_auditor": RoleSpec(
        "style_perf_auditor", "roles/style_perf_auditor.md",
        frozenset({
            "list_hunks", "read_file_context", "run_static_check",
            "get_team_rules", "emit_finding",
        }), 8,
    ),
    "test_auditor": RoleSpec(
        "test_auditor", "roles/test_auditor.md",
        frozenset({"list_hunks", "read_file_context", "emit_finding"}), 8,
    ),
    "verifier": RoleSpec(
        "verifier", "roles/verifier.md",
        frozenset({"list_hunks", "fetch_original", "verify_finding"}), 4,
    ),
}

_REVIEWER_ROLES = ("bug_hunter", "security_auditor", "style_perf_auditor")
_COMPLETE_DECISION = "multi_role_complete"


def _json_value(value: Any) -> Any:
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    if hasattr(value, "__dataclass_fields__"):
        return asdict(value)
    return value


def _conflict_entry(value: Any) -> dict:
    """模型可能把 conflict 写成字符串，或写成缺 finding_id 的字典，这里统一形状。"""
    if isinstance(value, dict):
        entry = dict(value)
        if not entry.get("finding_id"):
            entry["finding_id"] = str(
                entry.get("id") or entry.get("type") or "unknown"
            )
        return entry
    return {"finding_id": str(value)}


def publish(board: Blackboard, key: str, value: Any,
            source: str, confidence: float, step: int) -> None:
    if key == "hunks":
        board.hunks = list(value)
        return
    if key == "original_diff_ref":
        decision = f"original_diff_ref:{value}"
        if decision not in board.decisions:
            board.decisions.append(decision)
        return
    if key == "finding":
        if not any(item.id == value.id for item in board.findings):
            board.findings.append(value)
    elif key == "verdict":
        # 同一 finding 的完全重复 verdict 不再追加；不同结论（冲突）保留。
        duplicate = any(
            item.finding_id == value.finding_id
            and item.status == value.status
            and item.reason == value.reason
            for item in board.verdicts
        )
        if not duplicate:
            board.verdicts.append(value)
    elif key == "conflict":
        entry = _conflict_entry(value)
        # 同一冲突可能被多个角色/轮次重复写入；报告要保留冲突，但不应重复计数。
        if entry not in board.conflicts:
            board.conflicts.append(entry)
    fact = Fact(value=_json_value(value), source=source,
                confidence=confidence, step=step)
    board.decisions.append("fact:" + json.dumps({
        "key": key,
        "fact": asdict(fact),
    }, ensure_ascii=False, sort_keys=True))


def _prompt(role: str) -> str:
    spec = ROLE_SPECS[role]
    path = Path(__file__).resolve().parents[1] / spec.prompt_path
    return path.read_text(encoding="utf-8")


def _message(
    role: Literal["system", "user", "assistant", "tool"],
    content: str, kind: Kind, step: int = 0,
) -> Message:
    return Message(
        role=role,
        content=content,
        tokens=count_tokens(content),
        kind=kind,
        pinned=kind in {"instruction", "goal"},
        step=step,
    )


def available_checkers() -> list[str]:
    return [name for name in ("ruff", "bandit") if shutil.which(name)]


def reviewer_messages(role: str, diff: str) -> list[Message]:
    prompt = _prompt(role)
    if role == "orchestrator":
        task = (
            "多角色评审第一步：调用 parse_diff 提交 unified diff，让共享黑板获得 hunk。"
            "不要直接输出报告或解释文字；成功调用一次 parse_diff 后即结束本轮。"
        )
    else:
        task = "审查 unified diff，并通过允许的工具提交有证据的 finding"
    payload: dict[str, Any] = {"task": task, "diff": diff}
    if role != "orchestrator":
        payload["available_checkers"] = available_checkers()
    goal = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    return [
        _message("system", prompt, "instruction"),
        _message("user", goal, "goal"),
    ]


def verifier_messages(finding: Finding, original_diff: str,
                      reviewer_thought: str | None = None) -> list[Message]:
    prompt = _prompt("verifier")
    payload = {
        "finding": finding.model_dump(mode="json"),
        "fetch_original_result": original_diff,
    }
    if reviewer_thought is not None:
        prompt += "\nDprime 消融组允许参考下列审查者 thought，但仍须核对原始 diff。"
        payload["reviewer_thought"] = reviewer_thought
    goal = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    return [
        _message("system", prompt, "instruction"),
        _message("user", goal, "goal"),
    ]


def _append_response(messages: list[Message], response, step: int) -> None:
    content = response.content or json.dumps(
        {"tool_calls": response.tool_calls}, ensure_ascii=False, sort_keys=True
    )
    message = _message(
        "assistant", content, "plan" if response.tool_calls else "decision", step
    )
    message.tool_calls = response.tool_calls or None
    messages.append(message)


def _append_result(messages: list[Message], result: ToolResult, step: int,
                   tool_call_id: str | None = None) -> None:
    content = result.content if result.ok else json.dumps(
        {"ok": False, "error": result.error}, ensure_ascii=False, sort_keys=True
    )
    message = _message("tool", content, "observation", step)
    message.pinned = False
    message.ref_id = result.ref_id
    message.tool_call_id = tool_call_id
    messages.append(message)


def _original_ref(board: Blackboard) -> str | None:
    prefix = "original_diff_ref:"
    for decision in reversed(board.decisions):
        if decision.startswith(prefix):
            return decision[len(prefix):]
    return None


async def _run_role(role: str, messages: list[Message], client: LLMClient,
                    trace: TraceWriter, board: Blackboard, store: ContentStore,
                    parent: RunState, ledger: list[int] | None = None,
                    role_token_budget: int | None = None) -> RunState:
    spec = ROLE_SPECS[role]
    state = RunState(
        run_id=parent.run_id,
        phase="PLAN",
        max_steps=spec.max_steps,
        token_budget=parent.token_budget,
        actor_role=role,
    )
    for step in range(1, spec.max_steps + 1):
        if ledger is not None and ledger[0] >= parent.token_budget:
            state.stop_reason = "budget_exceeded"
            break
        if role_token_budget is not None and state.used_tokens >= role_token_budget:
            board.decisions.append(
                f"role_budget:{role}:used={state.used_tokens}:"
                f"cap={role_token_budget}"
            )
            break
        state.step = step
        state.phase = "PLAN"
        started = time.perf_counter()
        try:
            response = await client.generate(messages, schemas_for_role(role))
        except LLMRequestError as exc:
            state.stop_reason = "blocked"
            board.conflicts.append({
                "finding_id": f"role_error:{role}",
                "status": "needs_human",
                "role": role,
                "error": f"{exc.code}: {exc.message}"[:500],
            })
            state.phase = "FAILED"
            break
        trace.record_response(state.run_id, step, role, response)
        state.used_tokens += response.input_tokens + response.output_tokens
        if ledger is not None:
            ledger[0] += response.input_tokens + response.output_tokens
        _append_response(messages, response, step)
        tool_name = None
        args_hash = None
        result_size = 0
        error_code = None
        stop_after_observe = not response.tool_calls

        if response.tool_calls:
            state.phase = "ACT"
            for call in response.tool_calls:
                tool_name = call["name"]
                args_hash = hashlib.sha256(
                    f"{tool_name}:{json.dumps(call['args'], sort_keys=True)}".encode()
                ).hexdigest()[:16]
                result = await dispatch(
                    role, tool_name, call["args"], state, board, store
                )
                _append_result(messages, result, step, call.get("id"))
                result_size += len(result.content)
                if not result.ok and result.error is not None:
                    error_code = result.error["code"]
                    if classify(error_code).strategy == "blocked":
                        stop_after_observe = True
                elif tool_name in {"emit_finding", "verify_finding"}:
                    stop_after_observe = True

        state.phase = "OBSERVE"
        level = budget_level(messages, state.token_budget)
        current_watermark = watermark(messages, state.token_budget)
        state.context_peak = max(
            state.context_peak, round(current_watermark * state.token_budget)
        )
        trace.emit(TraceEvent(
            step=step,
            run_id=state.run_id,
            role=role,
            phase=state.phase,
            input_tokens=response.input_tokens,
            output_tokens=response.output_tokens,
            tool=tool_name,
            args_hash=args_hash,
            result_size=result_size,
            latency_ms=(time.perf_counter() - started) * 1000,
            error_code=error_code,
            budget_level=level,
            context_watermark=current_watermark,
        ))
        def _record_summary(
            response, latency_ms: float,
            level: str = level, current_watermark: float = current_watermark,
        ) -> None:
            tokens = response.input_tokens + response.output_tokens
            state.used_tokens += tokens
            if ledger is not None:
                ledger[0] += tokens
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

        messages[:] = await apply_budget(
            messages, state.token_budget, store, client,
            on_response=_record_summary,
        )
        if stop_after_observe or level == "overflow":
            break
    state.phase = "DONE"
    return state


async def run_multi_role(diff: str, config: Config, client: LLMClient,
                         trace: TraceWriter, state: RunState, board: Blackboard,
                         store: ContentStore) -> ReviewReport:
    from review_runtime.aggregation.report import (
        apply_precision_filters,
        build_report,
        resolve_conflicts,
    )

    reviewer_roles = list(_REVIEWER_ROLES)
    if config.test_auditor:
        reviewer_roles.append("test_auditor")

    semaphore = asyncio.Semaphore(CONCURRENCY)
    histories: dict[str, list[Message]] = {}
    ledger = [state.used_tokens]  # 多角色共享的 token 账本，含父运行已消耗部分

    async def bounded(role: str) -> RunState | Exception:
        async with semaphore:
            try:
                messages = reviewer_messages(role, diff)
                role_budget = (
                    config.test_auditor_token_budget
                    if role == "test_auditor" else None
                )
                reviewer_state = await _run_role(
                    role, messages, client, trace, board, store, state,
                    ledger=ledger, role_token_budget=role_budget,
                )
                histories[role] = list(messages)
                return reviewer_state
            except Exception as exc:  # 单个角色失败不拖垮整组
                return exc

    reviewer_results = await asyncio.gather(
        *(bounded(role) for role in reviewer_roles)
    )
    for role, result in zip(reviewer_roles, reviewer_results, strict=True):
        if isinstance(result, Exception):
            board.conflicts.append({
                "finding_id": f"missing_role:{role}",
                "status": "needs_human",
                "role": role,
                "error": f"{type(result).__name__}: {result}"[:500],
            })
            continue
        state.used_tokens += result.used_tokens
        state.context_peak = max(state.context_peak, result.context_peak)
        state.step += result.step
    if ledger[0] >= state.token_budget:
        state.stop_reason = "budget_exceeded"

    if config.precision_mode:
        before = len(board.findings)
        board.findings[:] = apply_precision_filters(board.findings)
        dropped = before - len(board.findings)
        if dropped:
            board.decisions.append(f"precision_filter:dropped={dropped}")

    ref_id = _original_ref(board)
    if ref_id is None:
        raise ValueError("Multi-role review requires the original diff reference")
    independent = bool(GROUP_CONFIGS[config.group]["verifier_independent"])
    verifier_client = client
    source_client = getattr(client, "client", client)
    if independent and isinstance(source_client, OpenAICompatibleClient):
        verifier_client = OpenAICompatibleClient(
            model=os.getenv("LLM_MODEL_VERIFIER") or source_client.model,
            base_url=source_client.base_url,
            api_key=source_client.api_key,
        )
        wrap = getattr(client, "wrap", None)
        if wrap is not None:
            verifier_client = wrap(verifier_client)
    for finding in list(board.findings):
        if ledger[0] >= state.token_budget:
            break
        original = await dispatch(
            "verifier", "fetch_original", {"ref_id": ref_id}, state, board, store
        )
        if not original.ok:
            state.stop_reason = "blocked"
            state.phase = "FAILED"
            trace.checkpoint(state, board)
            return build_report(state, board, config.group)
        reviewer_thought = None
        if not independent:
            reviewer_thought = "\n".join(
                message.content
                for message in histories.get(finding.author_role, [])
                if message.role == "assistant"
            )
        messages = verifier_messages(
            finding, original.content, reviewer_thought=reviewer_thought
        )
        try:
            verifier_state = await _run_role(
                "verifier", messages, verifier_client, trace, board, store,
                state, ledger=ledger,
            )
        except Exception as exc:
            board.conflicts.append({
                "finding_id": finding.id,
                "status": "needs_human",
                "role": "verifier",
                "error": f"{type(exc).__name__}: {exc}"[:500],
            })
            continue
        state.used_tokens += verifier_state.used_tokens
        state.context_peak = max(state.context_peak, verifier_state.context_peak)
        state.step += verifier_state.step

    # 保留缺失角色/verifier 异常产生的 conflict，再并入冲突裁决结果。
    manual_conflicts = list(board.conflicts)
    resolved_findings, detected_conflicts = resolve_conflicts(
        board.findings, board.verdicts
    )
    if config.precision_mode:
        before = len(resolved_findings)
        resolved_findings = apply_precision_filters(resolved_findings)
        if len(resolved_findings) != before:
            board.decisions.append(
                f"precision_filter_post_resolve:dropped={before - len(resolved_findings)}"
            )
    board.findings[:] = resolved_findings
    board.conflicts[:] = manual_conflicts
    for conflict in detected_conflicts:
        if conflict not in board.conflicts:
            board.conflicts.append(conflict)
    if _COMPLETE_DECISION not in board.decisions:
        board.decisions.append(_COMPLETE_DECISION)
    if ledger[0] >= state.token_budget:
        state.stop_reason = "budget_exceeded"
        state.phase = "FAILED"
    else:
        state.stop_reason = "needs_human" if board.conflicts else "completed"
        state.phase = "DONE"
    trace.checkpoint(state, board)
    return build_report(state, board, config.group)
