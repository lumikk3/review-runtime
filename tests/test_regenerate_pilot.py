import os
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/regenerate_pilot.py"


def test_regenerate_pilot_refuses_without_api_key(tmp_path) -> None:
    env_file = tmp_path / "empty.env"
    env_file.write_text("", encoding="utf-8")
    env = os.environ.copy()
    env.pop("LLM_API_KEY", None)
    env["PYTHONIOENCODING"] = "utf-8"

    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--force", "--env-file", str(env_file)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        check=False,
    )

    assert result.returncode != 0
    assert "LLM_API_KEY" in result.stdout + result.stderr