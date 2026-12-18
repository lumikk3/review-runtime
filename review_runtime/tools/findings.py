from __future__ import annotations

import hashlib
import re

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from review_runtime.config import DEDUP_IOU_THRESHOLD
from review_runtime.models import (
    Blackboard,
    Category,
    Finding,
    RunState,
    Severity,
    ToolResult,
    ToolSpec,
    Verdict,
    VerdictStatus,
)
from review_runtime.runtime.errors import error_result
from review_runtime.runtime.roles import publish
from review_runtime.runtime.store import ContentStore
from review_runtime.runtime.tools import register
from review_runtime.tools.diff import (
    REVIEWER_ROLES,
    _parse_diff_document,
    fetch_original,
    original_diff_ref,
)


class EmitFindingParams(BaseModel):
    model_config = ConfigDict(extra="forbid")
    file: str
    line_start: int
    line_end: int
    category: Category
    rule_id: str | None = None
    severity: Severity
    evidence: str
    trigger: str
    suggestion: str
    confidence: float = Field(ge=0.0, le=1.0)
    author_role: str | None = Field(
        default=None, description="由运行时按调用角色填写，传入值会被忽略",
    )
    step: int | None = Field(
        default=None, description="由运行时按当前步数填写，传入值会被忽略",
    )


class VerifyFindingParams(BaseModel):
    model_config = ConfigDict(extra="forbid")
    finding_id: str


class DedupeFindingsParams(BaseModel):
    model_config = ConfigDict(extra="forbid")
    finding_ids: list[str]


def _finding_id(author_role: str, file: str, line_start: int,
                line_end: int, category: str) -> str:
    value = f"{author_role}:{file}:{line_start}:{line_end}:{category}"
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:16]


def _is_test_path(path: str) -> bool:
    normalized = path.replace("\\", "/")
    parts = normalized.split("/")
    name = parts[-1]
    return (
        "tests" in parts
        or name.startswith("test_")
        or name.endswith("_test.py")
    )


async def emit_finding(state: RunState, board: Blackboard, store: ContentStore,
                       **args):
    args.pop("author_role", None)
    args.pop("step", None)
    if state.actor_role == "test_auditor":
        if not _is_test_path(str(args.get("file", ""))):
            return error_result(
                "INVALID_ARG", "test_auditor 只能审查测试文件",
                "改为 tests/ 或 test_*.py 文件后重新提交",
            )
        if args.get("category") != "bug":
            return error_result(
                "INVALID_ARG", "test_auditor 的 category 只能是 bug",
                "把测试有效性缺陷按 bug 提交；纯风格问题不要提交",
            )
    try:
        finding = Finding(
            id=_finding_id(
                state.actor_role, args["file"], args["line_start"],
                args["line_end"], args["category"],
            ),
            author_role=state.actor_role,
            step=state.step,
            **args,
        )
    except ValidationError as exc:
        return error_result(
            "INVALID_ARG", str(exc), "按 Finding schema 修正后重新提交该条 finding"
        )
    existing = next((item for item in board.findings if item.id == finding.id), None)
    if existing is None:
        publish(
            board, "finding", finding,
            f"{finding.author_role}:emit_finding(file={finding.file})@step{finding.step}",
            finding.confidence, finding.step,
        )
        return finding
    return existing


def _iou(a: Finding, b: Finding) -> float:
    if a.file != b.file:
        return 0.0
    intersection = max(0, min(a.line_end, b.line_end) - max(a.line_start, b.line_start) + 1)
    union = max(a.line_end, b.line_end) - min(a.line_start, b.line_start) + 1
    return intersection / union if union else 0.0


def _is_duplicate(a: Finding, b: Finding) -> bool:
    return (
        a.category == b.category and _iou(a, b) > DEDUP_IOU_THRESHOLD
    ) or bool(a.rule_id and a.rule_id == b.rule_id and a.file == b.file)


def _tokens(text: str) -> set[str]:
    return set(re.findall(r"[A-Za-z_][A-Za-z0-9_]{3,}", text))


async def verify_finding(finding_id: str, state: RunState,
                         board: Blackboard, store: ContentStore):
    finding = next((item for item in board.findings if item.id == finding_id), None)
    if finding is None:
        return error_result(
            "NOT_FOUND", f"finding_id={finding_id} 不存在", "先确认已提交的 finding id"
        )
    # 验证是确定性的；同一个 finding 重复调用应返回首次结果，避免重复计费
    # 或把同一结论写成多条 verdict。真正的相反结论由冲突注入/裁决层保留。
    existing = next(
        (item for item in board.verdicts if item.finding_id == finding_id),
        None,
    )
    if existing is not None:
        return existing
    ref_id = original_diff_ref(board)
    if ref_id is None:
        return error_result(
            "NOT_FOUND", "缺少原始 diff 引用", "先由 orchestrator 调用 parse_diff"
        )
    original = await fetch_original(ref_id, store)
    if isinstance(original, ToolResult):
        return original
    parsed = _parse_diff_document(original)
    same_file = [hunk for hunk in parsed.hunks if hunk.file == finding.file]
    hunk = next((
        item for item in same_file
        if item.line_start <= finding.line_end and item.line_end >= finding.line_start
    ), None)
    evidence_source = ""
    if hunk:
        added_lines = set(parsed.added_lines.get(hunk.hunk_id, []))
        evidence_source = "\n".join(
            text for number, text in parsed.source_lines.get(hunk.hunk_id, [])
            if number in added_lines and finding.line_start <= number <= finding.line_end
        )
    code_exists = bool(evidence_source)
    cites_code = bool(_tokens(evidence_source) & _tokens(finding.evidence))
    trigger_valid = code_exists and cites_code and bool(finding.trigger.strip())
    fix_safe = code_exists and bool(finding.suggestion.strip())
    if not code_exists:
        status: VerdictStatus = "refuted"
        reason = "finding 的行号不在原始 diff 的新增行内"
    elif trigger_valid and fix_safe:
        status = "confirmed"
        reason = "finding 行号命中新增代码，evidence 引用了该行标识符，trigger 与 suggestion 完整"
    else:
        status = "downgraded"
        missing = []
        if not cites_code:
            missing.append("evidence 未引用该行代码")
        if not finding.trigger.strip():
            missing.append("trigger 为空")
        if not finding.suggestion.strip():
            missing.append("suggestion 为空")
        reason = "代码存在，但" + "、".join(missing)
    verdict = Verdict(
        finding_id=finding_id,
        status=status,
        code_exists=code_exists,
        trigger_valid=trigger_valid,
        fix_safe=fix_safe,
        reason=reason,
    )
    publish(
        board, "verdict", verdict,
        f"verifier:verify_finding(finding_id={finding_id})@step{state.step}",
        1.0, state.step,
    )
    return verdict


async def dedupe_findings(finding_ids: list[str], state: RunState,
                          board: Blackboard, store: ContentStore):
    selected: list[Finding] = []
    for finding_id in finding_ids:
        finding = next((item for item in board.findings if item.id == finding_id), None)
        if finding is None:
            return error_result(
                "NOT_FOUND", f"finding_id={finding_id} 不存在", "从黑板 finding 列表选择 id"
            )
        if not any(_is_duplicate(finding, kept) for kept in selected):
            selected.append(finding)
    return [finding.id for finding in selected]


def register_tools() -> None:
    register(ToolSpec(
        name="emit_finding",
        description="有原始代码证据时提交结构化 finding；没有证据或 schema 不合法时不要强行提交；返回带稳定 id 的 Finding。",
        params=EmitFindingParams,
        risk="write",
        idempotent=True,
        allowed_roles=REVIEWER_ROLES,
    ), emit_finding)
    register(ToolSpec(
        name="verify_finding",
        description="Verifier 核对 finding 时必须使用，内部会 fetch_original；不要参考审查者 thought；返回三问 Verdict。",
        params=VerifyFindingParams,
        risk="read",
        idempotent=True,
        allowed_roles=frozenset({"verifier"}),
    ), verify_finding)
    register(ToolSpec(
        name="dedupe_findings",
        description="Orchestrator 汇总前按确定性规则去重；不要用语义相似度替代；返回保留的 finding id 列表。",
        params=DedupeFindingsParams,
        risk="read",
        idempotent=True,
        allowed_roles=frozenset({"orchestrator"}),
    ), dedupe_findings)
