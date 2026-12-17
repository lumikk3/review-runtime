"""Demo 资产必须存在，避免文档里的截图/脚本路径失效。"""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/demo.ps1"
SCREENSHOTS = ROOT / "docs/screenshots"


def test_demo_script_runs_offline_fixture_and_dashboard() -> None:
    text = SCRIPT.read_text(encoding="utf-8")

    assert "minimal.diff" in text
    assert "review_runtime.dashboard" in text
    assert "deterministic replay" in text
    assert "LLM_API_KEY" not in text


def test_demo_screenshots_exist_and_are_not_empty() -> None:
    for name in ("dashboard.png", "timeline.png", "findings.png", "demo.gif"):
        path = SCREENSHOTS / name
        assert path.is_file(), path
        assert path.stat().st_size > 10_000, path