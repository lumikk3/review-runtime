from __future__ import annotations

import hashlib
from types import SimpleNamespace

from review_runtime.models import ReviewReport
from review_runtime.runtime.provenance import git_sha, report_metadata


def test_report_metadata_records_live_model_and_versions(monkeypatch) -> None:
    monkeypatch.setenv("GIT_SHA", "deadbeef")
    git_sha.cache_clear()

    metadata = report_metadata(
        "diff", SimpleNamespace(model="demo-model"), "D"
    )

    assert metadata["schema_version"] == 1
    assert metadata["group"] == "D"
    assert metadata["model"] == "demo-model"
    assert metadata["evaluation_mode"] == "live"
    assert metadata["prompt_version"]
    assert metadata["git_sha"] == "deadbeef"
    assert metadata["diff_sha256"] == hashlib.sha256(b"diff").hexdigest()
    git_sha.cache_clear()


def test_metadata_is_runtime_only_and_not_in_model_schema() -> None:
    schema = ReviewReport.model_json_schema()

    assert "metadata" not in schema["properties"]
    report = ReviewReport(
        run_id="r", group="A", findings=[], verdicts=[], conflicts=[],
        stop_reason="completed", metrics={}, metadata={"model": "m"},
    )
    assert report.metadata["model"] == "m"