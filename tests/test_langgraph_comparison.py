import json

import pytest

from benchmarks.langgraph_multi_role import (
    _extract_json,
    build_graph,
    normalize_findings,
)
from review_runtime.llm import LLMResponse


def test_extract_json_accepts_fenced_payload() -> None:
    payload = _extract_json('```json\n{"findings": []}\n```')
    assert payload == {"findings": []}


def test_normalize_findings_rejects_invalid_rows_and_keeps_contract() -> None:
    findings, dropped = normalize_findings(
        [
            {
                "file": "src/app.py",
                "line_start": 4,
                "line_end": 6,
                "category": "bug",
                "severity": "minor",
                "evidence": "x",
            },
            {"file": "src/app.py", "line_start": 9, "line_end": 1,
             "category": "bug", "severity": "minor"},
            {"file": "", "line_start": 1, "line_end": 1,
             "category": "bug", "severity": "minor"},
        ],
        "bug_hunter",
    )
    assert dropped == 2
    assert len(findings) == 1
    assert findings[0]["author_role"] == "bug_hunter"
    assert findings[0]["category"] == "bug"


async def test_graph_merges_duplicate_role_findings_without_network() -> None:
    pytest.importorskip("langgraph")

    class FakeClient:
        async def generate(self, messages, tools):
            finding = {
                "file": "src/app.py",
                "line_start": 4,
                "line_end": 6,
                "category": "bug",
                "severity": "major",
                "evidence": "same evidence",
            }
            return LLMResponse(json.dumps({"findings": [finding]}), [], 10, 5)

    graph = build_graph(FakeClient())
    state = await graph.ainvoke({
        "diff": "diff --git a/src/app.py b/src/app.py\n+bug",
        "raw_findings": [],
        "usage": [],
        "errors": [],
        "findings": [],
        "raw_count": 0,
        "merged_count": 0,
    })
    assert state["raw_count"] == 3
    assert state["merged_count"] == 1
    assert state["errors"] == []
    assert sum(item["input_tokens"] for item in state["usage"]) == 30