import json
import sys
from pathlib import Path

from review_runtime.config import GROUP_CONFIGS
from review_runtime.evals.metrics import (
    DEFAULT_DATASET,
    METRIC_KEYS,
    SAMPLE_DATASET,
    SAMPLE_WARNING,
)
from review_runtime.evals.metrics import main as metrics_main
from review_runtime.evals.runner import DiskCachingClient, run_experiments
from review_runtime.llm import LLMResponse
from review_runtime.models import Message


async def test_disk_cache_is_shared_across_client_instances(tmp_path) -> None:
    class CountingClient:
        def __init__(self):
            self.calls = 0

        async def generate(self, messages, tools):
            self.calls += 1
            return LLMResponse("cached", [], 3, 2)

    messages = [Message("user", "same input", 2, "goal")]
    first = CountingClient()
    cached = DiskCachingClient(first, tmp_path)
    await cached.generate(messages, [])
    await cached.generate(messages, [])
    assert first.calls == 1

    second = CountingClient()
    resumed = DiskCachingClient(second, tmp_path)
    response = await resumed.generate(messages, [])
    assert second.calls == 0
    assert response.content == "cached"
    assert len(list(tmp_path.glob("*.json"))) == 1


def test_group_configs_change_only_the_declared_variable() -> None:
    assert tuple(GROUP_CONFIGS) == ("A", "B", "C", "D", "Dprime", "Dprecision")
    assert GROUP_CONFIGS["A"] == {
        "multi_role": False, "context_budget": False,
        "self_review_rounds": 0, "verifier_independent": None,
    }
    assert GROUP_CONFIGS["B"]["context_budget"] is True
    assert GROUP_CONFIGS["C"]["self_review_rounds"] == 2
    assert GROUP_CONFIGS["D"]["multi_role"] is True
    assert GROUP_CONFIGS["D"]["verifier_independent"] is True
    assert GROUP_CONFIGS["D"]["token_budget"] == 300_000
    assert GROUP_CONFIGS["D"]["max_steps"] == 48
    assert GROUP_CONFIGS["Dprime"]["verifier_independent"] is False
    assert GROUP_CONFIGS["Dprime"]["token_budget"] == 300_000
    assert GROUP_CONFIGS["Dprime"]["max_steps"] == 48
    assert GROUP_CONFIGS["Dprecision"]["verifier_independent"] is True
    assert GROUP_CONFIGS["Dprecision"]["precision_mode"] is True
    assert GROUP_CONFIGS["Dprecision"]["test_auditor"] is True
    assert GROUP_CONFIGS["Dprecision"]["test_auditor_token_budget"] == 40_000


def test_disk_cache_client_exposes_model(tmp_path) -> None:
    class ModelClient:
        model = "test-model"

        async def generate(self, messages, tools):
            return LLMResponse("ok", [], 1, 1)

    cached = DiskCachingClient(ModelClient(), tmp_path)
    assert cached.model == "test-model"


def test_runner_writes_eighteen_independent_traces_and_metrics_cli_reads_them(
    tmp_path, monkeypatch, capsys
) -> None:
    monkeypatch.chdir(tmp_path)
    out = tmp_path / "reports"
    traces = tmp_path / "traces"

    result = run_experiments(
        tuple(GROUP_CONFIGS), str(SAMPLE_DATASET), out, traces
    )

    assert result["warning"] == SAMPLE_WARNING
    assert result["evaluation_mode"] == "deterministic_replay"
    assert result["is_real_model"] is False
    assert result["metric_schema_version"] == 2
    assert len(result["runs"]) == 18
    assert len(list(traces.glob("*.jsonl"))) == 18
    assert len({run["run_id"] for run in result["runs"]}) == 18
    assert set(result["group_summaries"]) == set(GROUP_CONFIGS)
    for run in result["runs"]:
        assert tuple(run["metrics"]) == METRIC_KEYS
        assert all(
            value is None or isinstance(value, (int, float))
            for value in run["metrics"].values()
        )
        assert Path(run["trace"]).is_file()
    saved = json.loads((out / "experiments.json").read_text(encoding="utf-8"))
    assert saved["warning"] == SAMPLE_WARNING
    assert len(saved["runs"]) == 18

    by_case_group = {(run["case_id"], run["group"]): run for run in result["runs"]}
    assert by_case_group[("minimal-security", "A")]["metrics"]["recall"] == 1.0
    assert by_case_group[("items-empty", "D")]["metrics"]["recall"] == 1.0
    safe_dprime = by_case_group[("safe-parameterized", "Dprime")]["metrics"]
    assert safe_dprime["recall"] is None
    assert safe_dprime["negative_case_accuracy"] == 1.0
    assert safe_dprime["false_positive_rate"] == 0.0
    b_run = by_case_group[("minimal-security", "B")]["run_id"]
    c_run = by_case_group[("minimal-security", "C")]["run_id"]

    def orchestrator_responses(run_id):
        records = [
            json.loads(line)
            for line in (traces / f"{run_id}.jsonl").read_text(encoding="utf-8").splitlines()
        ]
        return [
            record for record in records
            if record.get("type") == "llm_response"
            and record.get("role") == "orchestrator"
        ]

    assert len(orchestrator_responses(b_run)) == 2
    assert len(orchestrator_responses(c_run)) == 4

    rerun = run_experiments(tuple(GROUP_CONFIGS), str(SAMPLE_DATASET), out, traces)
    rerun_by_case_group = {
        (run["case_id"], run["group"]): run for run in rerun["runs"]
    }
    assert rerun_by_case_group[("minimal-security", "D")]["metrics"]["recall"] == 1.0
    assert len(list(traces.glob("*.jsonl"))) == 18

    monkeypatch.setattr(sys, "argv", [
        "metrics", "--from-trace", str(traces), "--dataset", str(SAMPLE_DATASET),
    ])
    metrics_main()
    cli_result = json.loads(capsys.readouterr().out)
    assert cli_result["warning"] == SAMPLE_WARNING
    assert len(cli_result["runs"]) == 18
    assert all(
        tuple(run["metrics"]) == METRIC_KEYS for run in cli_result["runs"]
    )


def test_builtin_twelve_case_dataset_replays_all_groups_offline(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    out = tmp_path / "reports"
    traces = tmp_path / "traces"

    result = run_experiments(
        tuple(GROUP_CONFIGS), str(DEFAULT_DATASET), out, traces
    )

    assert result["warning"] == SAMPLE_WARNING
    assert result["evaluation_mode"] == "deterministic_replay"
    assert len(result["runs"]) == 72
    assert len(list(traces.glob("*.jsonl"))) == 72
    assert set(result["group_summaries"]) == set(GROUP_CONFIGS)
    for summary in result["group_summaries"].values():
        # 9 个正例全部命中；3 个负例不再以 recall=0 混入分母。
        assert summary["recall"] == 1.0
        assert summary["negative_cases"] == 3
        assert summary["negative_case_accuracy"] == 1.0
        assert summary["false_positive_rate"] == 0.0
        assert summary["stuck_or_overflow_events"] == 0.0
    for run in result["runs"]:
        records = [
            json.loads(line)
            for line in Path(run["trace"]).read_text(encoding="utf-8").splitlines()
        ]
        checkpoints = [item for item in records if item.get("type") == "checkpoint"]
        assert checkpoints[-1]["state"]["stop_reason"] == "completed"
