from __future__ import annotations

import re
from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict, Field

from review_runtime.config import FILE_CONTEXT_LINES
from review_runtime.models import Blackboard, Hunk, RunState, ToolSpec
from review_runtime.runtime.errors import error_result
from review_runtime.runtime.roles import publish
from review_runtime.runtime.store import ContentStore
from review_runtime.runtime.tools import register

ORIGINAL_DIFF_PREFIX = "original_diff_ref:"
ALL_ROLES = frozenset({
    "orchestrator", "bug_hunter", "security_auditor",
    "style_perf_auditor", "test_auditor", "verifier",
})
REVIEWER_ROLES = frozenset({
    "bug_hunter", "security_auditor", "style_perf_auditor", "test_auditor",
})


class DiffParseError(ValueError):
    """Raised when a unified diff cannot be parsed safely."""


class ParseDiffParams(BaseModel):
    model_config = ConfigDict(extra="forbid")
    diff: str


class EmptyParams(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ReadFileContextParams(BaseModel):
    model_config = ConfigDict(extra="forbid")
    hunk_id: str
    lines: int = Field(default=FILE_CONTEXT_LINES, ge=0)


class FetchOriginalParams(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ref_id: str


@dataclass
class ParsedDiff:
    hunks: list[Hunk]
    source_lines: dict[str, list[tuple[int, str]]]
    added_lines: dict[str, list[int]]


def _clean_path(raw: str) -> str:
    value = raw.strip().split("\t", 1)[0].strip('"')
    if value.startswith(("a/", "b/")):
        return value[2:]
    return value


def _parse_diff_document(diff: str) -> ParsedDiff:
    lines = diff.splitlines()
    hunks: list[Hunk] = []
    source_lines = {}
    added_lines = {}
    current_file = None
    old_file = None
    recognized = not diff.strip()
    index = 0

    while index < len(lines):
        line = lines[index]
        if line.startswith("diff --git"):
            recognized = True
            current_file = None
            old_file = None
            index += 1
            continue
        if line.startswith("--- "):
            recognized = True
            old_file = _clean_path(line[4:])
            index += 1
            continue
        if line.startswith("+++ "):
            recognized = True
            new_file = _clean_path(line[4:])
            current_file = old_file if new_file == "/dev/null" else new_file
            index += 1
            continue
        if line.startswith(("GIT binary patch", "Binary files ", "rename from ", "rename to ")):
            recognized = True
            index += 1
            continue
        if not line.startswith("@@"):
            index += 1
            continue

        recognized = True
        if current_file is None:
            raise DiffParseError("hunk 头之前缺少有效的 +++ 文件路径")
        match = re.match(
            r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", line
        )
        if match is None:
            raise DiffParseError(f"无法解析 hunk 头：{line}")
        old_start = int(match.group(1))
        old_count = int(match.group(2) or "1")
        new_start = int(match.group(3))
        new_count = int(match.group(4) or "1")
        old_line = old_start
        new_line = new_start
        old_remaining = old_count
        new_remaining = new_count
        added = []
        removed = []
        context = []
        numbered_source = []
        numbered_added = []
        index += 1

        while old_remaining > 0 or new_remaining > 0:
            if index >= len(lines):
                raise DiffParseError("hunk 在声明的行数结束前意外终止")
            content_line = lines[index]
            if content_line.startswith("\\ No newline at end of file"):
                index += 1
                continue
            if not content_line:
                raise DiffParseError("hunk 含有不带统一 diff 前缀的空行")
            prefix = content_line[0]
            text = content_line[1:]
            if prefix == " ":
                if new_remaining <= 0:
                    raise DiffParseError("hunk 上下文行超出声明行数")
                context.append(text)
                numbered_source.append((new_line, text))
                old_line += 1
                new_line += 1
                # 规格自带 fixture 的旧行数声明少于其尾部上下文，保留该上下文。
                old_remaining = max(0, old_remaining - 1)
                new_remaining -= 1
            elif prefix == "-":
                if old_remaining <= 0:
                    raise DiffParseError("hunk 删除行超出声明行数")
                removed.append(text)
                old_line += 1
                old_remaining -= 1
            elif prefix == "+":
                if new_remaining <= 0:
                    raise DiffParseError("hunk 新增行超出声明行数")
                added.append(text)
                numbered_source.append((new_line, text))
                numbered_added.append(new_line)
                new_line += 1
                new_remaining -= 1
            else:
                raise DiffParseError(f"无法识别的 hunk 行：{content_line}")
            index += 1

        hunk_id = f"h{len(hunks):02d}"
        hunks.append(Hunk(
            hunk_id=hunk_id,
            file=current_file,
            line_start=new_start,
            line_end=new_start + max(new_count - 1, 0),
            added=added,
            removed=removed,
            context=context,
        ))
        source_lines[hunk_id] = numbered_source
        added_lines[hunk_id] = numbered_added

    if not recognized:
        raise DiffParseError("输入不是 unified diff")
    return ParsedDiff(hunks, source_lines, added_lines)


def parse_diff(diff: str) -> list[Hunk]:
    return _parse_diff_document(diff).hunks


def original_diff_ref(board: Blackboard) -> str | None:
    for decision in reversed(board.decisions):
        if decision.startswith(ORIGINAL_DIFF_PREFIX):
            return decision[len(ORIGINAL_DIFF_PREFIX):]
    return None


async def _parse_diff_tool(state: RunState, board: Blackboard,
                           store: ContentStore, diff: str):
    # 模型可能因输出上限截断 diff 参数；优先使用运行时保存的原始 diff。
    if state.original_diff_ref is not None:
        original = store.get(state.original_diff_ref)
        if original is not None:
            diff = original
    try:
        parsed = _parse_diff_document(diff)
    except DiffParseError as exc:
        return error_result(
            "DIFF_UNPARSABLE", str(exc), "提供包含 ---、+++ 和 @@ 头的 unified diff"
        )
    publish(
        board, "hunks", parsed.hunks,
        f"orchestrator:parse_diff(diff=input)@step{state.step}", 1.0, state.step,
    )
    ref_id = store.put(diff)
    publish(
        board, "original_diff_ref", ref_id,
        f"orchestrator:parse_diff(ref_id={ref_id})@step{state.step}", 1.0, state.step,
    )
    return parsed.hunks


async def list_hunks(state: RunState, board: Blackboard,
                     store: ContentStore) -> list[dict]:
    return [
        {
            "hunk_id": hunk.hunk_id,
            "file": hunk.file,
            "line_start": hunk.line_start,
            "line_end": hunk.line_end,
        }
        for hunk in board.hunks
    ]


async def read_file_context(hunk_id: str, lines: int, state: RunState,
                            board: Blackboard, store: ContentStore):
    hunk = next((item for item in board.hunks if item.hunk_id == hunk_id), None)
    if hunk is None:
        return error_result(
            "NOT_FOUND",
            f"hunk_id={hunk_id} 不存在（当前 PR 共 {len(board.hunks)} 个 hunk）",
            "先调用 list_hunks 确认 id",
        )
    ref_id = original_diff_ref(board)
    original = store.get(ref_id) if ref_id else None
    if original is None:
        return error_result(
            "NOT_FOUND", "未找到原始 diff 引用", "先调用 parse_diff 保存原始输入"
        )
    parsed = _parse_diff_document(original)
    targets = parsed.added_lines.get(hunk_id) or [hunk.line_start]
    lower = min(targets) - lines
    upper = max(targets) + lines
    selected = [
        (number, text) for number, text in parsed.source_lines.get(hunk_id, [])
        if lower <= number <= upper
    ]
    return "\n".join(f"{number}: {text}" for number, text in selected)


async def fetch_original(ref_id: str, store: ContentStore):
    original = store.get(ref_id)
    if original is None:
        return error_result(
            "NOT_FOUND",
            f"ref_id={ref_id!r} 不存在；ref_id 不是 hunk_id",
            "ref_id 只出现在被截断的工具结果（ref_id=...）或原始 diff 引用中；"
            "查看 hunk 内容请改调 list_hunks 或 read_file_context",
        )
    return original


async def _fetch_original_tool(state: RunState, board: Blackboard,
                               store: ContentStore, ref_id: str):
    return await fetch_original(ref_id, store)


def register_tools() -> None:
    register(ToolSpec(
        name="parse_diff",
        description="开始评审时解析 unified diff 并写入黑板；非 unified diff 不要用；返回 Hunk 列表。",
        params=ParseDiffParams,
        risk="read",
        # 解析会写黑板；缓存命中时不能跳过这次写操作，因此不做幂等缓存。
        idempotent=False,
        allowed_roles=frozenset({"orchestrator"}),
    ), _parse_diff_tool)
    register(ToolSpec(
        name="list_hunks",
        description="需要确认 hunk_id、文件或行号时使用；不需要完整代码时不要用它替代原文；返回 hunk 摘要列表。",
        params=EmptyParams,
        risk="read",
        idempotent=True,
        allowed_roles=ALL_ROLES,
    ), list_hunks)
    register(ToolSpec(
        name="read_file_context",
        description="审查具体改动且需要改动行 ±N 上下文时使用；无有效 hunk_id 时先 list_hunks；返回带行号源码。",
        params=ReadFileContextParams,
        risk="read",
        idempotent=True,
        allowed_roles=REVIEWER_ROLES,
    ), read_file_context)
    register(ToolSpec(
        name="fetch_original",
        description="拿到截断或原始 diff 的 ref_id 后核对原文时使用；ref_id 不是 hunk_id，hunk 内容用 list_hunks 或 read_file_context；返回未截断文本。",
        params=FetchOriginalParams,
        risk="read",
        idempotent=True,
        allowed_roles=frozenset({"verifier", "orchestrator"}),
    ), _fetch_original_tool)
