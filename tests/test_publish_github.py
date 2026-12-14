from __future__ import annotations

import json
from pathlib import Path

import pytest

from review_runtime.publish.github import (
    PublishError,
    build_review_payload,
    format_comment,
    main,
    plan_comments,
    publish_report,
    resolve_pr,
    resolve_repo,
)


def _finding(**overrides) -> dict:
    base = {
        "id": "f-cart",
        "file": "app/cart.py",
        "line_start": 13,
        "line_end": 13,
        "category": "bug",
        "severity": "major",
        "evidence": "return items[0]",
        "trigger": "购物车为空时索引越界",
        "suggestion": "空列表时返回 None",
        "confidence": 0.9,
    }
    base.update(overrides)
    return base


def _report(*findings, group="B", stop_reason="completed") -> dict:
    return {
        "run_id": "review-abc",
        "group": group,
        "findings": list(findings),
        "verdicts": [],
        "conflicts": [],
        "stop_reason": stop_reason,
        "metrics": {},
    }


def _transport_returning(*responses):
    calls = []

    def transport(url, payload, headers):
        calls.append((url, payload, headers))
        status, body = responses[min(len(calls) - 1, len(responses) - 1)]
        return status, body

    transport.calls = calls
    return transport


def test_plan_comments_keeps_major_and_above() -> None:
    report = _report(
        _finding(id="b", severity="blocker"),
        _finding(id="m", severity="major", line_start=20),
        _finding(id="n", severity="minor", line_start=30),
        _finding(id="t", severity="nit", line_start=40),
    )
    comments, stats = plan_comments(report)
    assert [item["severity"] for item in comments] == ["blocker", "major"]
    assert stats["total"] == 4
    assert stats["kept"] == 2
    assert stats["skipped_low_severity"] == 2


def test_plan_comments_dedupes_same_line_keeping_highest_severity() -> None:
    report = _report(
        _finding(id="weak", severity="major"),
        _finding(id="strong", severity="blocker"),
    )
    comments, stats = plan_comments(report)
    assert len(comments) == 1
    assert comments[0]["finding_id"] == "strong"
    assert stats["skipped_duplicate"] == 1


def test_plan_comments_caps_at_limit() -> None:
    report = _report(*[
        _finding(id=f"f{i}", line_start=i + 1) for i in range(25)
    ])
    comments, stats = plan_comments(report, max_comments=20)
    assert len(comments) == 20
    assert stats["skipped_overflow"] == 5


def test_plan_comments_skips_invalid_line() -> None:
    report = _report(_finding(line_start=0))
    comments, stats = plan_comments(report)
    assert comments == []
    assert stats["skipped_invalid_line"] == 1


def test_plan_comments_respects_custom_threshold() -> None:
    report = _report(_finding(severity="minor"))
    assert plan_comments(report)[0] == []
    comments, _ = plan_comments(report, min_severity="minor")
    assert len(comments) == 1


def test_build_review_payload_shape() -> None:
    comments = [{"path": "app/cart.py", "line": 13, "side": "RIGHT", "body": "x"}]
    payload = build_review_payload(comments, "summary")
    assert payload["event"] == "COMMENT"
    assert payload["body"] == "summary"
    assert payload["comments"] == [
        {"path": "app/cart.py", "line": 13, "side": "RIGHT", "body": "x"}
    ]


def test_format_comment_carries_evidence_and_metadata() -> None:
    body = format_comment(_finding(), group="D")
    assert "major · bug" in body
    assert "app/cart.py:13" in body
    assert "return items[0]" in body
    assert "购物车为空时索引越界" in body
    assert "空列表时返回 None" in body
    assert "group D" in body
    assert "f-cart" in body


def test_format_comment_handles_backticks_in_evidence() -> None:
    body = format_comment(_finding(evidence="```python\nx = 1\n```"))
    assert body.count("````") >= 2


def test_publish_dry_run_never_calls_transport() -> None:
    def boom(*_args, **_kwargs):
        raise AssertionError("dry-run 不应发请求")

    result = publish_report(
        _report(_finding()), repo="o/r", pr=1, token="t",
        dry_run=True, transport=boom,
    )
    assert result["published"] is False
    assert result["dry_run"] is True
    assert result["stats"]["kept"] == 1
    assert result["endpoint"].endswith("/repos/o/r/pulls/1/reviews")


def test_publish_requires_token() -> None:
    with pytest.raises(PublishError):
        publish_report(_report(_finding()), repo="o/r", pr=1, token="   ",
                       dry_run=False, transport=lambda *a: (201, "{}"))


def test_publish_posts_and_returns_url() -> None:
    transport = _transport_returning(
        (201, json.dumps({"id": 99, "html_url": "https://github.com/o/r/pull/1#pullrequestreview-99"}))
    )
    result = publish_report(
        _report(_finding()), repo="o/r", pr=1, token="t",
        dry_run=False, transport=transport,
    )
    assert result["published"] is True
    assert result["review_id"] == 99
    assert result["html_url"].endswith("99")
    url, payload, headers = transport.calls[0]
    assert url == "https://api.github.com/repos/o/r/pulls/1/reviews"
    assert headers["Authorization"] == "Bearer t"
    assert payload["comments"][0]["line"] == 13


def test_publish_422_raises_with_line_hint() -> None:
    transport = _transport_returning((422, '{"message":"line must be part of the diff"}'))
    with pytest.raises(PublishError) as exc:
        publish_report(_report(_finding()), repo="o/r", pr=1, token="t",
                       dry_run=False, transport=transport)
    assert "422" in str(exc.value)
    assert "diff" in str(exc.value)


def test_publish_retries_then_succeeds() -> None:
    transport = _transport_returning(
        (503, "unavailable"), (503, "unavailable"), (201, "{}")
    )
    delays: list[float] = []
    result = publish_report(
        _report(_finding()), repo="o/r", pr=1, token="t", dry_run=False,
        transport=transport, sleep=delays.append,
    )
    assert result["published"] is True
    assert len(transport.calls) == 3
    assert delays == [1.0, 2.0]


def test_publish_gives_up_after_retries() -> None:
    transport = _transport_returning((503, "unavailable"))
    with pytest.raises(PublishError):
        publish_report(_report(_finding()), repo="o/r", pr=1, token="t",
                       dry_run=False, transport=transport, sleep=lambda _: None)
    assert len(transport.calls) == 3


def test_resolve_repo_accepts_explicit_and_rejects_bad() -> None:
    assert resolve_repo("owner/name") == "owner/name"
    with pytest.raises(PublishError):
        resolve_repo("owner-only")


def test_resolve_pr_from_event_file(tmp_path, monkeypatch) -> None:
    event = tmp_path / "event.json"
    event.write_text(json.dumps({"pull_request": {"number": 42}}), encoding="utf-8")
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event))
    monkeypatch.delenv("GITHUB_REF", raising=False)
    assert resolve_pr() == 42


def test_resolve_pr_from_ref(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(tmp_path / "missing.json"))
    monkeypatch.setenv("GITHUB_REF", "refs/pull/7/merge")
    assert resolve_pr() == 7


def test_cli_dry_run_writes_plan(tmp_path, monkeypatch, capsys) -> None:
    report_path = tmp_path / "review.json"
    report_path.write_text(json.dumps(_report(_finding())), encoding="utf-8")
    monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")
    monkeypatch.setenv("GITHUB_REF", "refs/pull/3/merge")

    code = main(["--report", str(report_path), "--dry-run"])
    payload = json.loads(capsys.readouterr().out)
    assert code == 0
    assert payload["ok"] is True
    assert payload["dry_run"] is True
    assert payload["stats"]["kept"] == 1


def test_cli_missing_report(tmp_path, capsys) -> None:
    code = main(["--report", str(tmp_path / "nope.json"), "--dry-run"])
    assert code == 3
    assert "找不到报告" in capsys.readouterr().err
