from __future__ import annotations

import asyncio
import hashlib
import json
import os
import shutil
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from review_runtime.config import CONCURRENCY, GROUP_CONFIGS, Config
from review_runtime.llm import LLMClient, OpenAICompatibleClient
from review_runtime.models import (
    Blackboard,
    Fact,
    Finding,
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
        board.verdicts.append(value)
    elif key == "conflict":
        board.conflicts.append(_conflict_entry(value))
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


def _message(role: str, content: str, kind: str, step: int = 0) -> Message:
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
    payload = {"task": task, "diff": diff}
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
                    parent: RunState) -> RunState:
    spec = ROLE_SPECS[role]
    state = RunState(
        run_id=parent.run_id,
        phase="PLAN",
        max_steps=spec.max_steps,
        token_budget=parent.token_budget,
        actor_role=role,
    )
    for step in range(1, spec.max_steps + 1):
        state.step = step
        state.phase = "PLAN"
        started = time.perf_counter()
        response = await client.generate(messages, schemas_for_role(role))
        trace.record_response(state.run_id, step, role, response)
        state.used_tokens += response.input_tokens + response.output_tokens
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
                    f"{tool_name}:{json.dumps(call['args'], sort_keys=True)}".encode("utf-8")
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
        messages[:] = await apply_budget(
            messages, state.token_budget, store, client
        )
        if stop_after_observe or level == "overflow":
            break
    state.phase = "DONE"
    return state


async def run_multi_role(diff: str, config: Config, client: LLMClient,
                         trace: TraceWriter, state: RunState, board: Blackboard,
                         store: ContentStore) -> ReviewReport:
    from review_runtime.aggregation.report import build_report, resolve_conflicts

    semaphore = asyncio.Semaphore(CONCURRENCY)
    histories: dict[str, list[Message]] = {}

    async def bounded(role: str) -> RunState:
        async with semaphore:
            messages = reviewer_messages(role, diff)
            reviewer_state = await _run_role(
                role, messages, client, trace, board, store, state
            )
            histories[role] = list(messages)
            return reviewer_state

    reviewer_states = await asyncio.gather(
        *(bounded(role) for role in _REVIEWER_ROLES)
    )
    for reviewer_state in reviewer_states:
        state.used_tokens += reviewer_state.used_tokens
        state.context_peak = max(state.context_peak, reviewer_state.context_peak)
        state.step += reviewer_state.step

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
        verifier_state = await _run_role(
            "verifier", messages, verifier_client, trace, board, store, state
        )
        state.used_tokens += verifier_state.used_tokens
        state.context_peak = max(state.context_peak, verifier_state.context_peak)
        state.step += verifier_state.step

    board.findings[:], board.conflicts[:] = resolve_conflicts(
        board.findings, board.verdicts
    )
    if _COMPLETE_DECISION not in board.decisions:
        board.decisions.append(_COMPLETE_DECISION)
    if state.used_tokens >= state.token_budget:
        state.stop_reason = "budget_exceeded"
        state.phase = "FAILED"
    else:
        state.stop_reason = "needs_human" if board.conflicts else "completed"
        state.phase = "DONE"
    trace.checkpoint(state, board)
    return build_report(state, board, config.group)
