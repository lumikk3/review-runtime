"""命令行入口：python -m review_runtime.publish ..."""

from __future__ import annotations

from .github import main

if __name__ == "__main__":
    raise SystemExit(main())
