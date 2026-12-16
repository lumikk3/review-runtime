from __future__ import annotations

import asyncio
import json
import shutil
import tempfile
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict

from review_runtime.config import TOOL_TIMEOUT_S
from review_runtime.models import Blackboard, RunState, ToolResult, ToolSpec
from review_runtime.runtime.errors import error_result
from review_runtime.runtime.store import ContentStore
from review_runtime.runtime.tools import register
from review_runtime.tools.diff import (
    REVIEWER_ROLES,
    _parse_diff_document,
    original_diff_ref,
)


class RunStaticCheckParams(BaseModel):
    model_config = ConfigDict(extra="forbid")
    hunk_id: str
    checkers: list[str]


class GetTeamRulesParams(BaseModel):
    model_config = ConfigDict(extra="forbid")
    category: str


async def _run_checker(checker: str, path: Path):
    executable = shutil.which(checker)
    if executable is None:
        return error_result(
            "NOT_FOUND", f"未安装外部检查器 {checker!r}", "安装检查器或从 checkers 中移除"
        )
    if checker == "ruff":
        command = [executable, "check", "--output-format", "json", str(path)]
    else:
        command = [executable, "-f", "json", str(path)]
    process = await asyncio.create_subprocess_exec(
        *command,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, stderr = await asyncio.wait_for(
            process.communicate(), timeout=TOOL_TIMEOUT_S
        )
    except TimeoutError:
        process.kill()
        await process.communicate()
        return error_result(
            "TIMEOUT", f"{checker} 子进程超过 {TOOL_TIMEOUT_S}s", "退避后重试或跳过该检查器"
        )
    if process.returncode not in (0, 1):
        return error_result(
            "PARSE_ERROR",
            stderr.decode("utf-8", errors="replace") or f"{checker} 执行失败",
            "检查输入源码与检查器配置",
        )
    try:
        return json.loads(stdout.decode("utf-8") or ("[]" if checker == "ruff" else "{}"))
    except json.JSONDecodeError as exc:
        return error_result("PARSE_ERROR", str(exc), "检查外部工具 JSON 输出")


async def run_static_check(hunk_id: str, checkers: list[str], state: RunState,
                           board: Blackboard, store: ContentStore):
    unsupported = [checker for checker in checkers if checker not in {"ruff", "bandit"}]
    if unsupported:
        return error_result(
            "INVALID_ARG", f"不支持的检查器：{unsupported}", "checkers 仅支持 ruff、bandit"
        )
    hunk = next((item for item in board.hunks if item.hunk_id == hunk_id), None)
    if hunk is None:
        return error_result(
            "NOT_FOUND", f"hunk_id={hunk_id} 不存在", "先调用 list_hunks 确认 id"
        )
    ref_id = original_diff_ref(board)
    original = store.get(ref_id) if ref_id else None
    if original is None:
        return error_result(
            "NOT_FOUND", "未找到原始 diff 引用", "先调用 parse_diff 保存原始输入"
        )
    parsed = _parse_diff_document(original)
    numbered_source = parsed.source_lines.get(hunk_id, [])
    source = "\n".join(text for _, text in numbered_source) + "\n"
    aggregated: dict[str, list[dict[str, Any]]] = {}

    with tempfile.TemporaryDirectory(prefix="review-static-") as directory:
        source_path = Path(directory) / Path(hunk.file).name
        source_path.write_text(source, encoding="utf-8")
        for checker in checkers:
            output = await _run_checker(checker, source_path)
            if isinstance(output, ToolResult):
                return output
            raw_issues = output if checker == "ruff" else output.get("results", [])
            for issue in raw_issues:
                if checker == "ruff":
                    rule_id = issue.get("code") or "ruff-parse-error"
                    location = issue.get("location") or {}
                    local_line = location.get("row") or issue.get("row") or 1
                    message = issue.get("message", "")
                else:
                    rule_id = issue["test_id"]
                    local_line = issue["line_number"]
                    message = issue["issue_text"]
                if 1 <= local_line <= len(numbered_source):
                    line_number = numbered_source[local_line - 1][0]
                else:
                    line_number = hunk.line_start + local_line - 1
                aggregated.setdefault(rule_id, []).append({
                    "line": line_number,
                    "message": message,
                    "checker": checker,
                })

    return {
        rule_id: sorted(issues, key=lambda issue: (issue["line"], issue["message"]))
        for rule_id, issues in sorted(aggregated.items())
    }


async def get_team_rules(category: str, state: RunState, board: Blackboard,
                         store: ContentStore):
    rules_path = Path(__file__).with_name("team_rules.json")
    rules = json.loads(rules_path.read_text(encoding="utf-8"))
    if category not in rules:
        return error_result(
            "NOT_FOUND", f"没有 category={category!r} 的团队规则", "使用 bug、security、performance 或 style"
        )
    return {"category": category, "rules": rules[category]}


def register_tools() -> None:
    register(ToolSpec(
        name="run_static_check",
        description="需要对 hunk 运行 ruff 或 bandit 时使用；检查器未安装时不要反复调用；返回按 rule_id 聚合的问题行。",
        params=RunStaticCheckParams,
        risk="read",
        idempotent=True,
        allowed_roles=REVIEWER_ROLES,
        timeout_s=TOOL_TIMEOUT_S,
    ), run_static_check)
    register(ToolSpec(
        name="get_team_rules",
        description="安全或风格性能审查需要团队约束时使用；与代码证据核对前不要直接当成 finding；返回本地规则内容。",
        params=GetTeamRulesParams,
        risk="read",
        idempotent=True,
        allowed_roles=frozenset({"security_auditor", "style_perf_auditor"}),
    ), get_team_rules)
