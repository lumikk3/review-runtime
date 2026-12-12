"""fetch_original 的 ref_id 语义：不得把 hunk_id 当 ref_id，错误提示要指明正确工具。"""

import asyncio

import review_runtime.tools  # noqa: F401

from review_runtime.runtime.store import ContentStore
from review_runtime.runtime.tools import REGISTRY
from review_runtime.tools.diff import fetch_original


def test_fetch_original_rejects_hunk_id_with_guidance(tmp_path):
    store = ContentStore(tmp_path / "store.sqlite3")
    result = asyncio.run(fetch_original("h00", store))
    assert result.ok is False
    assert result.error["code"] == "NOT_FOUND"
    assert "hunk_id" in result.error["message"]
    assert "list_hunks" in result.error["hint"]
    assert "read_file_context" in result.error["hint"]


def test_fetch_original_description_mentions_hunk_id():
    spec, _ = REGISTRY["fetch_original"]
    assert "不是 hunk_id" in spec.description
    assert "list_hunks" in spec.description


def test_fetch_original_returns_stored_content(tmp_path):
    store = ContentStore(tmp_path / "store.sqlite3")
    ref_id = store.put("原始 diff 内容")
    assert asyncio.run(fetch_original(ref_id, store)) == "原始 diff 内容"
