"""兼容入口：把参数转交给 review_runtime.evals.evaluate。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from review_runtime.evals.evaluate import main  # noqa: E402

if __name__ == "__main__":
    main()