from pathlib import Path

import yaml

WORKFLOW = Path(".github/workflows/ci.yml")
MINIMAL_DIFF = Path("review_runtime/evals/fixtures/minimal.diff")
SAMPLE_DATASET = Path("review_runtime/evals/fixtures/sample.yaml")


def test_workflow_declares_test_and_smoke_jobs() -> None:
    workflow = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    jobs = workflow["jobs"]

    assert set(jobs) == {"test", "quality", "smoke", "sandbox"}
    assert jobs["test"]["strategy"]["matrix"]["python-version"] == ["3.11", "3.12"]
    for job in jobs.values():
        assert job["runs-on"] == "ubuntu-latest"
        assert job["env"]["LLM_API_KEY"] == ""

    test_steps = [step.get("run", "") for step in jobs["test"]["steps"]]
    assert any("python -m pytest -q" in step for step in test_steps)
    quality_steps = " ".join(
        step.get("run", "") for step in jobs["quality"]["steps"]
    )
    assert "ruff check" in quality_steps
    assert "mypy" in quality_steps
    assert "scripts/label_audit.py" in quality_steps
    assert "--cov-fail-under" in quality_steps
    smoke_steps = " ".join(step.get("run", "") for step in jobs["smoke"]["steps"])
    assert "review_runtime.cli review" in smoke_steps
    assert "review_runtime.evals.runner" in smoke_steps
    assert "review_runtime.evals.metrics" in smoke_steps
    assert "scripts/evaluate.py" in smoke_steps


def test_workflow_smoke_uses_existing_fixtures_and_metric_keys() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")

    assert MINIMAL_DIFF.is_file()
    assert SAMPLE_DATASET.is_file()
    assert "review_runtime/evals/fixtures/minimal.diff" in text
    assert "review_runtime/evals/fixtures/sample.yaml" in text
    for key in (
        "recall", "false_positive_rate", "line_accuracy", "hallucinated_findings",
        "context_peak_tokens", "cumulative_tokens", "cost_usd",
        "latency_p95_ms", "stuck_or_overflow_events",
    ):
        assert key in text
    assert "upload-artifact" in text


def test_sandbox_job_builds_smoke_tests_and_publishes_only_on_push() -> None:
    workflow = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    job = workflow["jobs"]["sandbox"]

    assert job["permissions"] == {"contents": "read", "packages": "write"}
    steps = job["steps"]
    build = next(step for step in steps if step.get("name") == "Build sandbox image")
    assert "docker build -t review-runtime-sandbox:py312" in build["run"]
    smoke = next(step for step in steps if step.get("name") == "Run real container smoke")
    assert "_run_sandbox" in smoke["run"]
    assert 'result["passed"] is True' in smoke["run"]
    publish = next(
        step for step in steps if step.get("name") == "Publish tested sandbox image"
    )
    assert publish["if"] == "github.event_name == 'push'"
    assert "ghcr.io/lumikk3/review-runtime-sandbox" in publish["env"]["IMAGE"]
    assert publish["run"].count("docker push") == 2
    assert "sha-${{ github.sha }}" in publish["run"]
