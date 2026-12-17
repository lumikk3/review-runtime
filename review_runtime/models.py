from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator
from pydantic.json_schema import SkipJsonSchema

Kind = Literal["instruction", "goal", "plan", "observation",
               "thought", "summary", "decision"]
Phase = Literal["PLAN", "ACT", "OBSERVE", "DONE", "FAILED", "NEEDS_HUMAN"]
Risk = Literal["read", "write", "destructive"]
Category = Literal["bug", "security", "performance", "style"]
Severity = Literal["blocker", "major", "minor", "nit"]
VerdictStatus = Literal["confirmed", "downgraded", "refuted", "needs_human"]


@dataclass
class Message:
    role: Literal["system", "user", "assistant", "tool"]
    content: str
    tokens: int
    kind: Kind
    pinned: bool = False
    ref_id: str | None = None
    step: int = 0
    tool_calls: list[dict] | None = None
    tool_call_id: str | None = None


@dataclass
class Hunk:
    hunk_id: str
    file: str
    line_start: int
    line_end: int
    added: list[str]
    removed: list[str]
    context: list[str]


class Finding(BaseModel):
    id: str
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
    author_role: str
    step: int

    @model_validator(mode="after")
    def check_range(self):
        if self.line_end < self.line_start:
            raise ValueError("line_end must >= line_start")
        return self


class Verdict(BaseModel):
    finding_id: str
    status: VerdictStatus
    code_exists: bool
    trigger_valid: bool
    fix_safe: bool
    reason: str


@dataclass
class Fact:
    value: Any
    source: str
    confidence: float
    step: int


@dataclass
class Blackboard:
    hunks: list[Hunk] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    verdicts: list[Verdict] = field(default_factory=list)
    decisions: list[str] = field(default_factory=list)
    conflicts: list[dict] = field(default_factory=list)


@dataclass
class RunState:
    run_id: str
    phase: Phase
    step: int = 0
    max_steps: int = 20
    token_budget: int = 32_000
    used_tokens: int = 0
    context_peak: int = 0
    recent_actions: list[str] = field(default_factory=list)
    consecutive_failures: int = 0
    stop_reason: str | None = None
    original_diff_ref: str | None = None
    actor_role: str = "orchestrator"
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class ToolSpec:
    name: str
    description: str
    params: type[BaseModel]
    risk: Risk
    idempotent: bool
    allowed_roles: frozenset[str]
    timeout_s: float = 10.0


@dataclass
class ToolResult:
    ok: bool
    content: str
    truncated: bool = False
    full_size: int = 0
    ref_id: str | None = None
    error: dict | None = None


@dataclass
class TraceEvent:
    step: int
    run_id: str
    role: str
    phase: str
    input_tokens: int
    output_tokens: int
    tool: str | None
    args_hash: str | None
    result_size: int
    latency_ms: float
    error_code: str | None
    budget_level: str
    context_watermark: float
    # 终态快照字段：只由 attach_run_snapshot 附加到同一 trace 的最后一个事件。
    findings: list[dict] = field(default_factory=list)
    verdicts: list[dict] = field(default_factory=list)
    stop_reason: str | None = None
    context_peak: int | None = None
    token_budget: int | None = None


class ReviewReport(BaseModel):
    run_id: str
    group: str
    findings: list[Finding]
    verdicts: list[Verdict]
    conflicts: list[dict]
    stop_reason: str
    metrics: dict[str, float]
    # 运行时写入的可追溯信息；不进入模型可见的 JSON Schema，避免模型伪造。
    metadata: SkipJsonSchema[dict[str, Any]] = Field(default_factory=dict)
