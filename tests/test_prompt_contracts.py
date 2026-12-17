"""锁定角色 prompt 的关键契约，避免改文案时悄悄放宽安全/输出约束。"""

from pathlib import Path

from review_runtime.config import PROMPT_VERSION

ROLES = Path(__file__).resolve().parents[1] / "review_runtime/roles"


def _text(name: str) -> str:
    return (ROLES / name).read_text(encoding="utf-8")


def test_reviewers_keep_schema_and_evidence_contracts() -> None:
    for name in ("bug_hunter.md", "security_auditor.md", "style_perf_auditor.md"):
        text = _text(name)
        assert "author_role" in text
        assert "step" in text
        assert "nit" in text
        assert "不猜测未出现在 diff 中的代码" in text
        assert "输出" in text
    for name in ("bug_hunter.md", "security_auditor.md"):
        assert "blocker" in _text(name)


def test_orchestrator_keeps_parse_first_and_human_gate() -> None:
    text = _text("orchestrator.md")

    assert "第一步必须调用 `parse_diff`" in text
    assert "needs_human" in text
    assert "run_tests" in text and "post_review_comment" in text
    assert "不自动裁决" in text


def test_verifier_keeps_independence_and_three_questions() -> None:
    text = _text("verifier.md")

    assert "code_exists" in text
    assert "trigger_valid" in text
    assert "fix_safe" in text
    assert "verify_finding" in text
    assert "不参考其他角色 thought" in text
    assert "不提交新 finding" in text


def test_prompt_version_is_date_stamped_for_regression() -> None:
    parts = PROMPT_VERSION.split("-")

    assert len(parts) == 4
    assert len(parts[0]) == 4 and parts[0].isdigit()
    assert len(parts[1]) == 2 and parts[1].isdigit()
    assert len(parts[2]) == 2 and parts[2].isdigit()
    assert parts[3].startswith("r") and parts[3][1:].isdigit()