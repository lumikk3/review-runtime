from dataclasses import dataclass
from typing import Literal

from review_runtime.models import ToolResult


@dataclass(frozen=True)
class Recovery:
    strategy: Literal["feed_back", "backoff", "repair", "blocked"]
    max_attempts: int


RECOVERY = {
    "INVALID_ARG": Recovery("feed_back", 1),
    "TIMEOUT": Recovery("backoff", 3),
    "RATE_LIMIT": Recovery("backoff", 3),
    "PARSE_ERROR": Recovery("repair", 1),
    "PERMISSION_DENIED": Recovery("blocked", 0),
    "DIFF_UNPARSABLE": Recovery("blocked", 0),
    "NOT_FOUND": Recovery("feed_back", 1),
    # 未预期的工具/运行时异常：不重试，但保持结构化返回，避免整次评审崩溃。
    "INTERNAL": Recovery("blocked", 0),
}

_DEFAULT_RECOVERY = Recovery("blocked", 0)


def classify(code: str) -> Recovery:
    return RECOVERY.get(code, _DEFAULT_RECOVERY)


def error_result(code: str, message: str, hint: str) -> ToolResult:
    return ToolResult(
        ok=False,
        content="",
        error={
            "code": code,
            "retryable": classify(code).strategy != "blocked",
            "message": message,
            "hint": hint,
        },
    )
