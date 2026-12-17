from pathlib import Path

import yaml

LIVE = Path(".github/workflows/eval-live.yml")
PILOT_DATASET = Path("review_runtime/evals/real_pilot/dataset.yaml")


def test_live_eval_is_manual_only_and_requires_api_key() -> None:
    workflow = yaml.safe_load(LIVE.read_text(encoding="utf-8"))
    # PyYAML 会把未加引号的 on 解析成布尔 True。
    trigger = workflow.get("on") or workflow.get(True)

    assert set(trigger) == {"workflow_dispatch"}
    job = workflow["jobs"]["evaluate"]
    assert job["timeout-minutes"] <= 60
    steps = job["steps"]
    guard = next(step for step in steps if step.get("name") == "Refuse to run without API key")
    assert "-z \"$LLM_API_KEY\"" in guard["run"]
    assert "::error::" in guard["run"]
    run = next(step for step in steps if step.get("name") == "Run live evaluation")
    assert "scripts/evaluate.py" in run["run"]
    assert "--baseline" in run["run"]
    assert "--repeats" in run["run"]
    assert "${{ inputs.dataset }}" in run["env"]["DATASET"]


def test_live_eval_defaults_to_pilot_and_never_echoes_secrets() -> None:
    text = LIVE.read_text(encoding="utf-8")

    assert PILOT_DATASET.is_file()
    assert "review_runtime/evals/real_pilot/dataset.yaml" in text
    assert "LLM_API_KEY: ${{ secrets.LLM_API_KEY }}" in text
    assert "echo $LLM_API_KEY" not in text
    assert "printenv" not in text