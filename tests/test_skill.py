import json
import os
import subprocess
import sys
from pathlib import Path

SKILL_DIR = Path("skills/code-review-runtime")
SCRIPT = (SKILL_DIR / "scripts" / "review.py").resolve()
FIXTURE = Path("review_runtime/evals/fixtures/minimal.diff").resolve()


def frontmatter(text: str) -> dict[str, str]:
    assert text.startswith("---\n"), "SKILL.md 必须以 YAML frontmatter 开头"
    header = text.split("---", 2)[1]
    fields = {}
    for line in header.strip().splitlines():
        if ":" in line:
            key, value = line.split(":", 1)
            fields[key.strip()] = value.strip()
    return fields


def test_skill_manifest_declares_name_and_description() -> None:
    fields = frontmatter((SKILL_DIR / "SKILL.md").read_text(encoding="utf-8"))

    assert fields["name"] == "code-review-runtime"
    assert len(fields["description"]) >= 30
    assert "diff" in fields["description"]


def test_skill_script_delegates_to_cli_help() -> None:
    process = subprocess.run(
        [sys.executable, str(SCRIPT), "--help"],
        capture_output=True, text=True, encoding="utf-8", timeout=60,
    )
    assert process.returncode == 0, process.stderr
    assert "--diff" in process.stdout
    assert "--group" in process.stdout


def test_skill_script_runs_replay_review(tmp_path) -> None:
    env = {
        key: value for key, value in os.environ.items()
        if key not in {
            "LLM_API_KEY", "LLM_BASE_URL", "LLM_MODEL",
            "LLM_MODEL_VERIFIER", "REVIEW_DATA_DIR",
        }
    }
    env["PYTHONIOENCODING"] = "utf-8"
    process = subprocess.run(
        [
            sys.executable, str(SCRIPT),
            "--diff", str(FIXTURE),
            "--group", "A",
            "--data-dir", str(tmp_path / "data"),
        ],
        cwd=tmp_path, env=env,
        capture_output=True, text=True, encoding="utf-8", timeout=180,
    )
    assert process.returncode == 0, process.stderr

    report_path = tmp_path / "reports" / "review.json"
    markdown_path = tmp_path / "reports" / "review.md"
    assert report_path.is_file()
    assert markdown_path.is_file()

    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["group"] == "A"
    assert report["run_id"].startswith("review-")
    assert report["stop_reason"]
    assert isinstance(report["metrics"], dict)
    assert json.loads(process.stdout)["run_id"] == report["run_id"]
    assert (tmp_path / "data" / "traces").is_dir()
