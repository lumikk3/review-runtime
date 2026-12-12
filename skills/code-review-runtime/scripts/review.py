"""Skill 入口：把参数原样转交给 review_runtime CLI 的 review 子命令。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from review_runtime.cli import main  # noqa: E402


def run(argv: list[str]) -> None:
    sys.argv = ["review-runtime", "review", *argv]
    main()


if __name__ == "__main__":
    run(sys.argv[1:])
