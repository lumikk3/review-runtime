"""把 ReviewReport 发布成 GitHub PR 的 review comment。

设计取舍：
- 只用标准库（urllib），不引入新依赖，与本项目「零新增依赖」的约定一致。
- 只评论 diff 新增行（side=RIGHT）。GitHub 本身也只允许评论 diff 内出现的行，
  这与 verify_finding 的「行号必须落在新增行」判定天然对齐。
- 默认只发 major 及以上，避免误报淹没 reviewer；评论数有上限，防止刷屏。
- HTTP 传输层可注入，便于测试时完全离线。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib import error, request

from review_runtime.runtime.observability import emit_audit, set_run_context

API_ROOT = "https://api.github.com"
SEVERITY_RANK = {"nit": 0, "minor": 1, "major": 2, "blocker": 3}
DEFAULT_MIN_SEVERITY = "major"
DEFAULT_MAX_COMMENTS = 20
MAX_BODY_CHARS = 60_000
RETRY_STATUS = frozenset({429, 500, 502, 503, 504})
RETRY_DELAYS = (1.0, 2.0)

Transport = Callable[[str, dict, dict], tuple[int, str]]


class PublishError(RuntimeError):
    """发布失败，消息面向使用者而非开发者。"""


@dataclass(frozen=True)
class Target:
    repo: str
    pr: int


def _severity_rank(value: Any) -> int:
    return SEVERITY_RANK.get(str(value).lower(), SEVERITY_RANK["major"])


def _fence(text: str) -> str:
    fence = "```"
    while fence in text:
        fence += "`"
    return f"{fence}\n{text}\n{fence}"


def format_comment(finding: dict, group: str = "") -> str:
    severity = str(finding.get("severity", "major"))
    category = str(finding.get("category", "bug"))
    path = str(finding.get("file", ""))
    start = int(finding.get("line_start", 0))
    end = int(finding.get("line_end", start))
    where = f"{path}:{start}" if end == start else f"{path}:{start}-{end}"
    evidence = str(finding.get("evidence", "")).strip()
    trigger = str(finding.get("trigger", "")).strip()
    suggestion = str(finding.get("suggestion", "")).strip()
    confidence = finding.get("confidence")
    finding_id = str(finding.get("id", ""))

    parts = [f"**{severity} · {category}** `{where}`", ""]
    if evidence:
        parts += ["**证据**", "", _fence(evidence), ""]
    if trigger:
        parts += [f"**触发**：{trigger}", ""]
    if suggestion:
        parts += [f"**建议**：{suggestion}", ""]
    meta = ["review-runtime"]
    if group:
        meta.append(f"group {group}")
    if isinstance(confidence, (int, float)):
        meta.append(f"confidence {confidence:.2f}")
    if finding_id:
        meta.append(f"finding `{finding_id}`")
    parts.append(f"<sub>{' · '.join(meta)}</sub>")
    return "\n".join(parts)


def plan_comments(report: dict, min_severity: str = DEFAULT_MIN_SEVERITY,
                  max_comments: int = DEFAULT_MAX_COMMENTS) -> tuple[list[dict], dict]:
    """把 findings 折算成可发布的评论计划，并返回过滤统计。"""
    threshold = _severity_rank(min_severity)
    group = str(report.get("group", ""))
    findings = report.get("findings") or []

    stats = {
        "total": len(findings),
        "kept": 0,
        "skipped_low_severity": 0,
        "skipped_invalid_line": 0,
        "skipped_duplicate": 0,
        "skipped_overflow": 0,
    }

    ordered = sorted(
        findings,
        key=lambda item: (-_severity_rank(item.get("severity")), str(item.get("file", "")),
                          int(item.get("line_start", 0) or 0)),
    )

    seen: set[tuple[str, int]] = set()
    planned: list[dict] = []
    for finding in ordered:
        if _severity_rank(finding.get("severity")) < threshold:
            stats["skipped_low_severity"] += 1
            continue
        path = str(finding.get("file", "")).strip()
        line = int(finding.get("line_start", 0) or 0)
        if not path or line < 1:
            stats["skipped_invalid_line"] += 1
            continue
        key = (path, line)
        if key in seen:
            stats["skipped_duplicate"] += 1
            continue
        if len(planned) >= max_comments:
            stats["skipped_overflow"] += 1
            continue
        seen.add(key)
        planned.append({
            "path": path,
            "line": line,
            "side": "RIGHT",
            "body": format_comment(finding, group),
            "finding_id": str(finding.get("id", "")),
            "severity": str(finding.get("severity", "")),
        })

    stats["kept"] = len(planned)
    return planned, stats


def build_review_payload(comments: list[dict], summary: str,
                         event: str = "COMMENT") -> dict:
    return {
        "event": event,
        "body": summary,
        "comments": [
            {"path": item["path"], "line": item["line"],
             "side": item.get("side", "RIGHT"), "body": item["body"]}
            for item in comments
        ],
    }


def build_summary(report: dict, comments: list[dict], stats: dict) -> str:
    group = str(report.get("group", "")) or "—"
    stop_reason = str(report.get("stop_reason", "")) or "—"
    lines = [
        "## review-runtime 自动评审",
        "",
        f"- 实验组：{group}",
        f"- 停止原因：{stop_reason}",
        f"- 本次评论：{stats['kept']} 条（原始 finding {stats['total']} 条）",
    ]
    dropped = [
        ("低严重度", stats["skipped_low_severity"]),
        ("重复位置", stats["skipped_duplicate"]),
        ("行号无效", stats["skipped_invalid_line"]),
        ("超出上限", stats["skipped_overflow"]),
    ]
    detail = "，".join(f"{name} {count} 条" for name, count in dropped if count)
    if detail:
        lines.append(f"- 已过滤：{detail}")
    if not comments:
        lines += ["", "未发现需要评论的问题。"]
    lines += [
        "",
        "> 这是自动评审的辅助结果，不阻断合并；请人工复核后再决定是否采纳。",
    ]
    return "\n".join(lines)


def resolve_repo(explicit: str | None = None) -> str:
    value = (explicit or os.getenv("GITHUB_REPOSITORY") or "").strip()
    if not re.fullmatch(r"[^/\s]+/[^/\s]+", value):
        raise PublishError(
            "缺少仓库信息：请传 --repo owner/name，或设置 GITHUB_REPOSITORY。"
        )
    return value


def resolve_pr(explicit: str | int | None = None) -> int:
    if explicit not in (None, ""):
        try:
            number = int(explicit)
        except (TypeError, ValueError) as exc:
            raise PublishError(f"PR 编号不合法：{explicit!r}") from exc
        if number <= 0:
            raise PublishError(f"PR 编号不合法：{explicit!r}")
        return number

    event_path = os.getenv("GITHUB_EVENT_PATH", "")
    if event_path and Path(event_path).is_file():
        try:
            data = json.loads(Path(event_path).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            data = {}
        for key in ("pull_request", "issue"):
            event_number = (data.get(key) or {}).get("number")
            if isinstance(event_number, int) and event_number > 0:
                return event_number
        if isinstance(data.get("number"), int) and data["number"] > 0:
            return data["number"]

    match = re.fullmatch(r"refs/pull/(\d+)/merge", os.getenv("GITHUB_REF", ""))
    if match:
        return int(match.group(1))
    raise PublishError(
        "缺少 PR 编号：请传 --pr，或在 GitHub Actions 中提供 GITHUB_EVENT_PATH / GITHUB_REF。"
    )


def _http_post(url: str, payload: dict, headers: dict, timeout: float = 20.0) -> tuple[int, str]:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = request.Request(url, data=data, method="POST", headers=headers)
    try:
        with request.urlopen(req, timeout=timeout) as response:
            return response.status, response.read().decode("utf-8", "replace")
    except error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace")
    except error.URLError as exc:
        raise PublishError(f"无法连接 GitHub API：{exc.reason}") from exc


def _status_error(status: int, body: str) -> PublishError:
    snippet = (body or "").strip()[:500]
    if status == 422:
        return PublishError(
            "GitHub 拒绝了评论（422）：通常是行号不在本次 diff 的新增行内，"
            f"或 PR 已关闭。原始响应：{snippet}"
        )
    if status in (401, 403):
        return PublishError(
            f"鉴权或权限不足（{status}）：确认 token 具备 pull-requests: write；"
            "来自 fork 的 pull_request 事件拿到的是只读 token，无法发评论。"
            f"原始响应：{snippet}"
        )
    if status == 404:
        return PublishError(
            f"仓库或 PR 不存在（404）：检查 --repo 与 --pr。原始响应：{snippet}"
        )
    return PublishError(f"GitHub API 返回 {status}：{snippet}")


def publish_report(report: dict, *, repo: str, pr: int, token: str,
                   dry_run: bool = True,
                   min_severity: str = DEFAULT_MIN_SEVERITY,
                   max_comments: int = DEFAULT_MAX_COMMENTS,
                   event: str = "COMMENT",
                   api_root: str = API_ROOT,
                   transport: Transport | None = None,
                   sleep: Callable[[float], None] = time.sleep) -> dict:
    if event not in {"COMMENT", "REQUEST_CHANGES"}:
        raise PublishError("event 只能是 COMMENT 或 REQUEST_CHANGES。")

    comments, stats = plan_comments(report, min_severity, max_comments)
    summary = build_summary(report, comments, stats)
    payload = build_review_payload(comments, summary, event)
    if len(summary) > MAX_BODY_CHARS:
        payload["body"] = summary[:MAX_BODY_CHARS]

    url = f"{api_root}/repos/{repo}/pulls/{pr}/reviews"
    result = {
        "published": False,
        "dry_run": dry_run,
        "endpoint": url,
        "event": event,
        "comments": [
            {"path": item["path"], "line": item["line"],
             "severity": item["severity"], "finding_id": item["finding_id"]}
            for item in comments
        ],
        "stats": stats,
        "payload": payload,
    }
    if dry_run:
        emit_audit(
            action="github_publish",
            decision="dry_run",
            repo=repo, pr=pr, event=event,
            planned_comments=len(comments), stats=stats,
        )
        return result
    if not token.strip():
        raise PublishError("缺少 GitHub token：请设置 GITHUB_TOKEN 或传 --token。")

    headers = {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {token.strip()}",
        "X-GitHub-Api-Version": "2022-11-28",
        "Content-Type": "application/json",
        "User-Agent": "review-runtime",
    }
    sender = transport or _http_post
    delay_index = 0
    while True:
        status, body = sender(url, payload, headers)
        if status < 400:
            break
        if status in RETRY_STATUS and delay_index < len(RETRY_DELAYS):
            sleep(RETRY_DELAYS[delay_index])
            delay_index += 1
            continue
        raise _status_error(status, body)

    try:
        created = json.loads(body) if body.strip() else {}
    except json.JSONDecodeError:
        created = {}
    result.update({
        "published": True,
        "review_id": created.get("id"),
        "html_url": created.get("html_url"),
    })
    emit_audit(
        action="github_publish",
        decision="published",
        repo=repo, pr=pr, event=event,
        planned_comments=len(comments), stats=stats,
        review_id=created.get("id"), html_url=created.get("html_url"),
    )
    return result


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="review-runtime-publish",
        description="把 reports 里的 ReviewReport 发布成 GitHub PR 评论",
    )
    parser.add_argument("--report", default="reports/review.json",
                        help="ReviewReport JSON 路径（默认 reports/review.json）")
    parser.add_argument("--repo", help="owner/name；缺省读 GITHUB_REPOSITORY")
    parser.add_argument("--pr", help="PR 编号；缺省从 GITHUB_EVENT_PATH 或 GITHUB_REF 推断")
    parser.add_argument("--token", help="GitHub token；缺省读 GITHUB_TOKEN")
    parser.add_argument("--min-severity", default=DEFAULT_MIN_SEVERITY,
                        choices=("nit", "minor", "major", "blocker"))
    parser.add_argument("--max-comments", type=int, default=DEFAULT_MAX_COMMENTS)
    parser.add_argument("--event", default="COMMENT",
                        choices=("COMMENT", "REQUEST_CHANGES"))
    parser.add_argument("--dry-run", action="store_true",
                        help="只打印将要发布的评论，不发请求")
    return parser


def _data_dir_for(report_path: Path) -> Path:
    """从 reports/review.json 向上找含 .review_data 的项目根。"""
    resolved = report_path.resolve()
    for parent in [resolved.parent, *resolved.parents[:4]]:
        candidate = parent / ".review_data"
        if candidate.is_dir():
            return candidate
    return resolved.parent / ".review_data"


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    report_path = Path(args.report)
    if not report_path.is_file():
        print(json.dumps({"ok": False, "error": f"找不到报告：{report_path}"},
                         ensure_ascii=False), file=sys.stderr)
        return 3
    try:
        report = json.loads(report_path.read_text(encoding="utf-8"))
        set_run_context(report.get("run_id", "unknown"), _data_dir_for(report_path))
        repo = resolve_repo(args.repo)
        pr = resolve_pr(args.pr)
        token = args.token or os.getenv("GITHUB_TOKEN", "")
        result = publish_report(
            report, repo=repo, pr=pr, token=token,
            dry_run=args.dry_run,
            min_severity=args.min_severity,
            max_comments=args.max_comments,
            event=args.event,
        )
    except PublishError as exc:
        emit_audit(action="github_publish", decision="error", error=str(exc)[:1000])
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False),
              file=sys.stderr)
        return 2
    except json.JSONDecodeError as exc:
        print(json.dumps({"ok": False, "error": f"报告不是合法 JSON：{exc}"},
                         ensure_ascii=False), file=sys.stderr)
        return 3

    print(json.dumps({"ok": True, **result}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())