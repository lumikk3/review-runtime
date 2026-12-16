from __future__ import annotations

import json
from pathlib import Path

import pytest

from review_runtime.evals.baseline import oneshot_run_id, run_oneshot
from review_runtime.evals.evaluate import evaluate
from review_runtime.evals.pricing import Pricing, load_pricing
from review_runtime.evals.stats import bootstrap_mean, per_case_differences
from review_runtime.llm import LLMResponse
from review_runtime.runtime.trace import TraceWriter

FIXTURE = Path("review_runtime/evals/fixtures/minimal.diff")
REPORT = {
    "run_id": "ignored",
    "group": "ignored",
    "findings": [{
        "id": "h00",
        "file": "app/db.py",
        "line_start": 4,
        "line_end": 4,
        "category": "security",
        "severity": "blocker",
        "evidence": 'return db.query(f"SELECT * FROM users WHERE id = {uid}")',
        "trigger": "untrusted uid reaches SQL",
        "suggestion": "use a parameterized query",
        "confidence": 0.9,
        "author_role": "oneshot",
        "step": 1,
    }],
    "verdicts": [],
    "conflicts": [],
    "stop_reason": "completed",
    "metrics": {},
}


class StubClient:
    def __init__(self, content: str) -> None:
        self.content = content
        self.calls = 0
        self.tools = None

    async def generate(self, messages, tools):
        self.calls += 1
        self.tools = tools
        return LLMResponse(self.content, [], 100, 50)


async def test_oneshot_baseline_writes_report_and_trace(tmp_path) -> None:
    diff = FIXTURE.read_text(encoding="utf-8")
    client = StubClient("```json\n" + json.dumps(REPORT) + "\n```")
    trace = TraceWriter(data_dir=tmp_path / "data", trace_dir=tmp_path / "traces")
    run_id = oneshot_run_id(diff)

    report = await run_oneshot(diff, client, trace)

    assert client.calls == 1
    assert client.tools == []
    assert report.run_id == run_id
    assert len(report.findings) == 1
    assert report.metrics["parse_ok"] == 1.0
    assert trace.events(run_id)[0].input_tokens == 100
    state, _ = trace.resume(run_id)
    assert state.stop_reason == "completed"


async def test_oneshot_parse_failure_is_counted_not_repaired(tmp_path) -> None:
    diff = FIXTURE.read_text(encoding="utf-8")
    client = StubClient("这不是 JSON")
    trace = TraceWriter(data_dir=tmp_path / "data")

    report = await run_oneshot(diff, client, trace)

    assert report.findings == []
    assert report.stop_reason == "parse_error"
    assert report.metrics["parse_ok"] == 0.0


def test_bootstrap_mean_and_empty_values() -> None:
    assert bootstrap_mean([]) is None
    assert bootstrap_mean([None, None]) is None
    result = bootstrap_mean([0.0, 1.0, 1.0], n_boot=200, seed=1)
    assert result is not None
    assert result["n"] == 3
    assert result["lower"] <= result["mean"] <= result["upper"]


def test_paired_differences_use_case_means() -> None:
    diffs = per_case_differences(
        {"a": [1.0, 1.0], "b": [0.0], "c": [None]},
        {"a": [0.0, 0.0], "b": [0.0], "c": [0.0]},
    )
    assert diffs == [1.0, 0.0]


def test_pricing_unknown_model_does_not_borrow_other_price(tmp_path) -> None:
    unknown = load_pricing(model="definitely-not-priced")
    assert unknown.known is False
    assert unknown.cost(1000, 1000) is None

    path = tmp_path / "pricing.yaml"
    path.write_text(
        "models:\n  custom:\n    input_usd_per_million: 1.0\n"
        "    output_usd_per_million: 2.0\n",
        encoding="utf-8",
    )
    pricing = load_pricing(path, model="custom")
    assert pricing.cost(1_000_000, 1_000_000) == 3.0
    assert Pricing("x", 0, 0, known=False).cost(1, 1) is None


def test_evaluate_offline_sample_with_repeats(tmp_path) -> None:
    result = evaluate(
        "review_runtime/evals/fixtures/sample.yaml",
        ("A",),
        out=tmp_path / "out",
        trace_dir=tmp_path / "traces",
        repeats=2,
        baseline=True,
        limit=1,
    )

    assert result["evaluation_mode"] == "deterministic_replay"
    assert result["repeats"] == 2
    assert result["baseline_skipped"] is True
    assert len(result["runs"]) == 2
    assert result["summary"]["A"]["n"] == 2
    assert (tmp_path / "out" / "evaluation.md").is_file()
    assert result["outputs"]["json"].endswith("evaluation.json")


def test_evaluate_rejects_live_mode_without_api_key(tmp_path, monkeypatch) -> None:
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    dataset = tmp_path / "dataset.yaml"
    dataset.write_text(
        "cases:\n  - case_id: real-1\n    diff_path: x.diff\n"
        "    labels: []\n    is_negative: true\n",
        encoding="utf-8",
    )
    (tmp_path / "x.diff").write_text("", encoding="utf-8")
    with pytest.raises(ValueError, match="LLM_API_KEY"):
        evaluate(str(dataset), ("A",), out=tmp_path / "out",
                 trace_dir=tmp_path / "traces")