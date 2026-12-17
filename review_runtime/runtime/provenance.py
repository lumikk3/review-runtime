"""报告的可追溯元数据：模型、prompt、diff 与代码版本。"""

from __future__ import annotations

import hashlib
import os
import subprocess
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

from review_runtime.config import PROMPT_VERSION
from review_runtime.llm import LLMClient, ReplayClient

SCHEMA_VERSION = 1


@lru_cache(maxsize=1)
def git_sha() -> str | None:
    """优先使用 CI 注入的 SHA，其次读取本地 git；打包环境没有 git 时返回 None。"""
    for name in ("GITHUB_SHA", "GIT_SHA", "CI_COMMIT_SHA"):
        value = os.getenv(name, "").strip()
        if value:
            return value
    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=Path(__file__).resolve().parents[2],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout.strip() or None


def report_metadata(diff: str, client: LLMClient, group: str) -> dict[str, Any]:
    replay = isinstance(client, ReplayClient)
    return {
        "schema_version": SCHEMA_VERSION,
        "group": group,
        "diff_sha256": hashlib.sha256(diff.encode("utf-8")).hexdigest(),
        "prompt_version": PROMPT_VERSION,
        "model": "replay" if replay else getattr(client, "model", None),
        "evaluation_mode": "deterministic_replay" if replay else "live",
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "git_sha": git_sha(),
    }