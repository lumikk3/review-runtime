from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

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


def test_human_review_comments_filters_bots_and_empty_bodies() -> None:
    comments = [
        {
            "user": {"login": "maintainer", "type": "User"},
            "body": "这里应该检查空列表。",
            "path": "app/cart.py",
            "line": 12,
            "side": "RIGHT",
        },
        {
            "user": {"login": "sourcery-ai[bot]", "type": "Bot"},
            "body": "机器人建议",
            "path": "app/cart.py",
            "line": 12,
            "side": "RIGHT",
        },
        {
            "user": {"login": "someone", "type": "User"},
            "body": "   ",
            "path": "app/cart.py",
            "line": 13,
        },
        {
            "user": {"login": "reviewer", "type": "User"},
            "body": "旧行也要保留",
            "path": "app/cart.py",
            "original_line": 8,
            "side": "LEFT",
        },
    ]
    kept = fetch_prs._human_review_comments(comments)
    assert [item["user"] for item in kept] == ["maintainer", "reviewer"]
    assert kept[0]["line"] == 12
    assert kept[1]["line"] is None
    assert kept[1]["line_is_outdated"] is True


def test_review_threads_markdown_marks_hints_not_labels() -> None:
    text = fetch_prs._review_threads_markdown(
        15585,
        {
            "title": "accept pytrace",
            "html_url": "https://github.com/pytest-dev/pytest/pull/15585",
        },
        [
            {
                "path": "src/_pytest/skipping.py",
                "line": 42,
                "original_line": 42,
                "side": "RIGHT",
                "line_is_outdated": False,
                "diff_hunk": "@@ -40,3 +42,4 @@",
                "body": "这里应该补测试。",
                "user": "maintainer",
                "created_at": "2026-01-01T00:00:00Z",
                "url": "https://example.test/comment",
                "in_reply_to_id": None,
            }
        ],
    )
    assert "pr-15585" in text
    assert "src/_pytest/skipping.py" in text
    assert "新文件第 42 行" in text
    assert "不是自动标签" in text


def test_group_review_comments_groups_human_comments_by_pr() -> None:
    comments = [
        {
            "user": {"login": "maintainer", "type": "User"},
            "body": "这里需要检查。",
            "pull_request_url": "https://api.github.com/repos/example/repo/pulls/2",
            "created_at": "2026-01-02T00:00:00Z",
        },
        {
            "user": {"login": "bot[bot]", "type": "Bot"},
            "body": "机器人建议",
            "pull_request_url": "https://api.github.com/repos/example/repo/pulls/3",
            "created_at": "2026-01-03T00:00:00Z",
        },
        {
            "user": {"login": "reviewer", "type": "User"},
            "body": "另一个问题。",
            "pull_request_url": "https://api.github.com/repos/example/repo/pulls/2",
            "created_at": "2026-01-04T00:00:00Z",
        },
    ]
    grouped = fetch_prs._group_review_comments(comments)
    assert [item["number"] for item in grouped] == [2]
    assert len(grouped[0]["review_comments"]) == 2


def test_fetch_reviewed_only_keeps_human_threads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    comments = [
        {
            "user": {"login": "maintainer", "type": "User"},
            "body": "这里需要检查空列表。",
            "path": "app/cart.py",
            "line": 12,
            "side": "RIGHT",
            "diff_hunk": "@@ -10,2 +12,3 @@",
            "html_url": "https://example.test/comment",
            "pull_request_url": "https://api.github.com/repos/example/repo/pulls/2",
            "created_at": "2026-01-02T01:00:00Z",
        },
        {
            "user": {"login": "bot[bot]", "type": "Bot"},
            "body": "机器人建议",
            "path": "app/cart.py",
            "line": 12,
            "side": "RIGHT",
            "pull_request_url": "https://api.github.com/repos/example/repo/pulls/2",
            "created_at": "2026-01-02T02:00:00Z",
        },
        {
            "user": {"login": "reviewer", "type": "User"},
            "body": "这个 PR 还没合并。",
            "path": "app/cart.py",
            "line": 10,
            "side": "RIGHT",
            "pull_request_url": "https://api.github.com/repos/example/repo/pulls/1",
            "created_at": "2026-01-01T01:00:00Z",
        },
    ]

    def detail(repo: str, number: int, token: str | None) -> dict:
        if number == 1:
            return {"number": 1, "merged_at": None}
        return {
            "number": 2,
            "title": "有人工评论",
            "html_url": "https://github.com/example/repo/pull/2",
            "merged_at": "2026-01-02T00:00:00Z",
            "head": {"sha": "c"},
            "base": {"sha": "d"},
            "user": {"login": "author"},
        }

    monkeypatch.setattr(
        fetch_prs, "_repo_review_comments", lambda *args, **kwargs: comments
    )
    monkeypatch.setattr(fetch_prs, "_license", lambda *args, **kwargs: "MIT")
    monkeypatch.setattr(fetch_prs, "_pr_detail", detail)
    monkeypatch.setattr(
        fetch_prs,
        "_fetch_diff",
        lambda *args, **kwargs: (200, SAMPLE.encode("utf-8")),
    )

    metadata = fetch_prs.fetch(
        "example/repo",
        1,
        tmp_path,
        scan_limit=2,
        min_lines=1,
        max_lines=100,
        since=None,
        max_diff_bytes=100_000,
        source="api",
        reviewed_only=True,
        review_pages=1,
    )

    assert [item["case_id"] for item in metadata] == ["pr-2"]
    assert metadata[0]["review_comment_count"] == 1
    dataset = (tmp_path / "dataset.yaml").read_text(encoding="utf-8")
    assert "pr-2" in dataset
    assert "pr-1" not in dataset
    assert "人工行内评论 1 条" in dataset
    reviews = json.loads((tmp_path / "reviews.json").read_text(encoding="utf-8"))
    assert len(reviews[0]["comments"]) == 1
    threads = (tmp_path / "review-threads.md").read_text(encoding="utf-8")
    assert "这里需要检查空列表。" in threads
    assert "https://github.com/example/repo/pull/2" in threads