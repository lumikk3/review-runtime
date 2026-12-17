from __future__ import annotations

import importlib.util
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/fetch_prs.py"
spec = importlib.util.spec_from_file_location("fetch_prs", SCRIPT)
assert spec and spec.loader
fetch_prs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fetch_prs)

SAMPLE = """diff --git a/app/cart.py b/app/cart.py
--- a/app/cart.py
+++ b/app/cart.py
@@ -1,2 +1,3 @@
-old
+new
+extra
"""


def test_diff_stats_and_files() -> None:
    assert fetch_prs._diff_files(SAMPLE) == ["app/cart.py"]
    assert fetch_prs._diff_stats(SAMPLE) == (2, 1)


def test_reviewable_filters_docs_and_lockfiles() -> None:
    docs = SAMPLE.replace("app/cart.py", "docs/readme.md")
    assert fetch_prs._reviewable(docs, 1, 100, 100_000)[0] is False

    lock = SAMPLE.replace("app/cart.py", "poetry.lock")
    assert fetch_prs._reviewable(lock, 1, 100, 100_000)[0] is False

    binary = SAMPLE + "Binary files a/logo.png and b/logo.png differ\n"
    assert fetch_prs._reviewable(binary, 1, 100, 100_000)[0] is False


def test_reviewable_enforces_line_and_size_limits() -> None:
    assert fetch_prs._reviewable(SAMPLE, 1, 3, 100_000)[0] is True
    assert fetch_prs._reviewable(SAMPLE, 4, 100, 100_000)[0] is False
    assert fetch_prs._reviewable(SAMPLE, 1, 100, 10)[0] is False


def test_parse_repo_rejects_invalid_name() -> None:
    assert fetch_prs._parse_repo("owner/repo") == "owner/repo"
    for value in ("owner", "owner/", "/repo", "a/b/c"):
        try:
            fetch_prs._parse_repo(value)
        except SystemExit:
            pass
        else:
            raise AssertionError(f"应拒绝 {value!r}")