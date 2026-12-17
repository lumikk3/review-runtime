"""从公开 GitHub 仓库抓取已合并 PR 的 diff，生成待人工标注的数据集骨架。

只抓取公开数据；不会自动生成 labels，也不会为了改善分数修改标注。
默认输出到 reports/datasets/<owner>-<repo>/，避免把抓取结果误提交。

用法：
    python scripts/fetch_prs.py --repo pallets/flask --limit 30
    GITHUB_TOKEN=... python scripts/fetch_prs.py --repo owner/name --limit 30

筛选条件：
    - 已合并；
    - 默认 3-150 行改动（additions + deletions）；
    - 跳过 lock、生成代码、vendor、二进制和纯文档 PR；
    - 输出 prs.json 记录 PR URL / base / head / license，便于溯源。
"""

from __future__ import annotations

import argparse
import csv
import http.client
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

API = "https://api.github.com"
MAX_DIFF_BYTES = 200_000
SKIP_DIRS = (
    "vendor/", "node_modules/", "dist/", "build/", ".venv/",
    "__pycache__/", "site-packages/",
)
SKIP_SUFFIXES = (
    ".lock", ".min.js", ".min.css", ".png", ".jpg", ".jpeg", ".gif",
    ".pdf", ".zip", ".whl", ".tar", ".gz",
)
DOC_SUFFIXES = (".md", ".rst", ".txt", ".adoc")


class RateLimitError(RuntimeError):
    pass


def _request(
    url: str, accept: str, token: str | None, *, allow_partial: bool = False
) -> tuple[int, bytes, dict]:
    last_error: Exception | None = None
    for attempt in range(3):
        headers = {
            "Accept": accept,
            "User-Agent": "review-runtime-dataset-fetcher",
        }
        if token:
            headers["Authorization"] = f"Bearer {token}"
        request = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                chunks = []
                try:
                    while True:
                        chunk = response.read(65_536)
                        if not chunk:
                            break
                        chunks.append(chunk)
                except http.client.IncompleteRead as exc:
                    if not allow_partial or not exc.partial:
                        raise
                    chunks.append(exc.partial)
                return response.status, b"".join(chunks), dict(response.headers)
        except urllib.error.HTTPError as exc:
            headers = dict(exc.headers or {})
            if exc.code in {403, 429} and headers.get("X-RateLimit-Remaining") == "0":
                raise RateLimitError(
                    "GitHub API 速率受限；设置 GITHUB_TOKEN，或等 "
                    f"{headers.get('X-RateLimit-Reset', '未知')} 后重试"
                ) from exc
            return exc.code, exc.read(), headers
        except (
            urllib.error.URLError,
            TimeoutError,
            http.client.IncompleteRead,
            ConnectionResetError,
        ) as exc:
            last_error = exc
            time.sleep(0.5 * (attempt + 1))
    raise RuntimeError(f"网络请求失败（已重试 3 次）：{url}：{last_error}")


def _merged_prs(
    repo: str, scan_limit: int, token: str | None, since: str | None = None
) -> list[dict]:
    merged = []
    page = 1
    while len(merged) < scan_limit and page <= 10:
        url = (
            f"{API}/repos/{repo}/pulls?state=closed&per_page=100&page={page}"
        )
        status, body, _ = _request(url, "application/vnd.github+json", token)
        if status != 200:
            raise SystemExit(
                f"GitHub API 返回 {status}：{body[:300].decode('utf-8', 'replace')}"
            )
        payload = json.loads(body)
        if not payload:
            break
        for item in payload:
            if not item.get("merged_at"):
                continue
            if since and item["merged_at"][:10] < since:
                continue
            merged.append(item)
        page += 1
    return merged[:scan_limit]


def _parse_repo(value: str) -> str:
    parts = value.split("/")
    if len(parts) != 2 or not all(parts):
        raise SystemExit("--repo 必须是 owner/name 形式")
    return value


def _html_prs(repo: str, scan_limit: int, since: str | None = None) -> list[dict]:
    """API 受限时的回退：解析 GitHub PR 列表页嵌入的 JSON。"""
    merged = []
    page = 1
    while len(merged) < scan_limit and page <= 10:
        url = (
            f"https://github.com/{repo}/pulls?"
            "q=is%3Apr+is%3Amerged+sort%3Aupdated-desc&page=" + str(page)
        )
        status, body, _ = _request(url, "text/html", None, allow_partial=True)
        if status != 200:
            raise SystemExit(f"GitHub HTML 返回 {status}：{url}")
        text = body.decode("utf-8", "replace")
        marker = '<script type="application/json" data-target="react-app.embeddedData">'
        start = text.find(marker)
        if start == -1:
            raise SystemExit("GitHub 页面结构变化，找不到 embeddedData")
        start = text.find(">", start) + 1
        end = text.find("</script>", start)
        try:
            payload = json.loads(text[start:end])
        except json.JSONDecodeError as exc:
            raise SystemExit(
                "GitHub 页面不完整或结构变化；请重试，或设置 GITHUB_TOKEN 走 API。"
            ) from exc
        route = payload.get("payload", {}).get("repoPullsDashboardContentRoute", {})
        results = route.get("results", [])
        if not results:
            break
        for item in results:
            if not item.get("mergedAt"):
                continue
            if since and item["mergedAt"][:10] < since:
                continue
            merged.append({
                "number": item["number"],
                "title": item.get("title", ""),
                "html_url": item.get("permalink"),
                "merged_at": item["mergedAt"],
                "head": {"sha": item.get("headSha")},
                "base": {"sha": None},
                "user": {"login": (item.get("author") or {}).get("displayLogin")},
            })
        page += 1
    return merged[:scan_limit]


def _fetch_diff(
    repo: str, number: int, token: str | None, source: str
) -> tuple[int, bytes]:
    if source == "html":
        # patch-diff 是 GitHub 给 PR diff 的静态域名，避开 github.com 的
        # 不稳定重定向与 API 速率限制。
        return _request(
            f"https://patch-diff.githubusercontent.com/raw/{repo}/pull/{number}.diff",
            "text/plain", None,
        )[:2]
    return _request(
        f"{API}/repos/{repo}/pulls/{number}",
        "application/vnd.github.v3.diff",
        token,
    )[:2]


def _diff_files(diff: str) -> list[str]:
    files = []
    for line in diff.splitlines():
        if line.startswith("diff --git "):
            parts = line.split(" b/", 1)
            if len(parts) == 2:
                files.append(parts[1])
    return files


def _diff_stats(diff: str) -> tuple[int, int]:
    added = removed = 0
    for line in diff.splitlines():
        if line.startswith(("+++", "---")):
            continue
        if line.startswith("+"):
            added += 1
        elif line.startswith("-"):
            removed += 1
    return added, removed


def _skip_path(path: str) -> bool:
    lowered = path.lower()
    return (
        any(part in lowered for part in SKIP_DIRS)
        or lowered.endswith(SKIP_SUFFIXES)
    )


def _is_docs_only(files: list[str]) -> bool:
    return bool(files) and all(path.lower().endswith(DOC_SUFFIXES) for path in files)


def _reviewable(
    diff: str, min_lines: int, max_lines: int, max_bytes: int
) -> tuple[bool, str, list[str], int, int]:
    files = _diff_files(diff)
    if not files:
        return False, "没有可解析的文件头", files, 0, 0
    if _is_docs_only(files):
        return False, "纯文档改动", files, 0, 0
    if "Binary files " in diff:
        return False, "包含二进制文件", files, 0, 0
    reviewable_files = [path for path in files if not _skip_path(path)]
    if not reviewable_files:
        return False, "只包含 lock/vendor/生成文件", files, 0, 0
    added, removed = _diff_stats(diff)
    lines = added + removed
    if len(diff.encode("utf-8")) > max_bytes:
        return False, f"diff 超过 {max_bytes} 字节", files, added, removed
    if lines < min_lines:
        return False, f"改动只有 {lines} 行", files, added, removed
    if lines > max_lines:
        return False, f"改动 {lines} 行超过 {max_lines}", files, added, removed
    return True, "", files, added, removed


def _license(repo: str, token: str | None) -> str | None:
    status, body, _ = _request(
        f"{API}/repos/{repo}", "application/vnd.github+json", token
    )
    if status != 200:
        return None
    payload = json.loads(body)
    return (payload.get("license") or {}).get("spdx_id")


def fetch(
    repo: str,
    limit: int,
    output: Path,
    *,
    scan_limit: int,
    min_lines: int,
    max_lines: int,
    since: str | None,
    max_diff_bytes: int,
    source: str = "auto",
) -> list[dict]:
    token = os.getenv("GITHUB_TOKEN", "").strip() or None
    diff_source = "api"
    if source == "html":
        prs = _html_prs(repo, scan_limit, since)
        license_id = None
        diff_source = "html"
    else:
        try:
            prs = _merged_prs(repo, scan_limit, token, since)
            license_id = _license(repo, token)
        except RateLimitError:
            if source == "api":
                raise
            print("GitHub API 受限，回退到 HTML 列表。", file=sys.stderr)
            prs = _html_prs(repo, scan_limit, since)
            license_id = None
            diff_source = "html"
    output.mkdir(parents=True, exist_ok=True)
    cases = []
    metadata = []
    for pr in prs:
        if len(cases) >= limit:
            break
        number = pr["number"]
        try:
            status, diff_bytes = _fetch_diff(repo, number, token, diff_source)
        except RateLimitError:
            if source == "auto" and diff_source == "api":
                print(f"PR #{number} API diff 受限，回退到 HTML。", file=sys.stderr)
                diff_source = "html"
                try:
                    status, diff_bytes = _fetch_diff(
                        repo, number, token, diff_source
                    )
                except RuntimeError as exc:
                    print(f"跳过 PR #{number}：diff 下载失败：{exc}", file=sys.stderr)
                    continue
            else:
                print(f"跳过 PR #{number}：diff 速率受限", file=sys.stderr)
                continue
        except RuntimeError as exc:
            print(f"跳过 PR #{number}：diff 下载失败：{exc}", file=sys.stderr)
            continue
        if status in {403, 429} and source == "auto" and diff_source == "api":
            print(f"PR #{number} API diff 受限，回退到 HTML。", file=sys.stderr)
            diff_source = "html"
            status, diff_bytes = _fetch_diff(repo, number, token, diff_source)
        if status != 200:
            print(f"跳过 PR #{number}：diff 返回 {status}", file=sys.stderr)
            continue
        diff = diff_bytes.decode("utf-8", errors="replace")
        ok, reason, files, added, removed = _reviewable(
            diff, min_lines, max_lines, max_diff_bytes
        )
        if not ok:
            print(f"跳过 PR #{number}：{reason}", file=sys.stderr)
            continue
        name = f"pr-{number}.diff"
        (output / name).write_bytes(diff_bytes)
        cases.append(
            f"  # {pr.get('html_url', '')} @ {pr['merged_at']}\n"
            f"  - case_id: pr-{number}\n"
            f"    diff_path: {name}\n"
            "    labels: []  # TODO: 人工标注 file/line_start/line_end/category/severity\n"
            "    is_negative: false\n"
        )
        metadata.append({
            "case_id": f"pr-{number}",
            "diff_path": name,
            "pr_url": pr.get("html_url"),
            "title": pr.get("title", ""),
            "author": (pr.get("user") or {}).get("login"),
            "merged_at": pr.get("merged_at"),
            "base_sha": (pr.get("base") or {}).get("sha"),
            "head_sha": (pr.get("head") or {}).get("sha"),
            "license": license_id,
            "files": files,
            "additions": added,
            "deletions": removed,
        })
        print(
            f"[{len(cases)}/{limit}] 已保存 PR #{number} "
            f"({added}+/{removed}-，{pr.get('title', '')[:50]})"
        )
        time.sleep(0.2)

    header = (
        "# 由 scripts/fetch_prs.py 生成的骨架；labels 必须人工标注后才能用于评测。\n"
        "# 不要把未标注数据的结果当作真实评测结论。\n"
        "# 标注协议见 docs/labeling.md；完成后用 scripts/label_audit.py 校验。\n"
        "cases:\n"
    )
    (output / "dataset.yaml").write_text(
        header + "".join(cases), encoding="utf-8", newline="\n"
    )
    (output / "prs.json").write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8", newline="\n",
    )
    with (output / "labeling.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow([
            "case_id", "pr_url", "title", "files", "additions", "deletions",
            "label_count", "notes",
        ])
        for item in metadata:
            writer.writerow([
                item["case_id"], item["pr_url"] or "", item["title"],
                "; ".join(item["files"]), item["additions"], item["deletions"],
                0, "",
            ])
    (output / "README.md").write_text(
        "# 真实 PR 数据集\n\n"
        "1. 逐条阅读 diff，把问题区间填入 `dataset.yaml` 的 `labels`。\n"
        "2. 标注协议见 `docs/labeling.md`；标签必须来自 diff，不要先看模型报告。\n"
        "3. `category` 只能是 bug/security/performance/style。\n"
        "4. `severity` 只能是 blocker/major/minor/nit。\n"
        "5. 没有问题的 PR 设为 `is_negative: true` 且 `labels: []`。\n"
        "6. 标完运行 `python scripts/label_audit.py --dataset "
        f"{output / 'dataset.yaml'}`。\n"
        "7. 校验通过后再跑 `python scripts/evaluate.py --dataset "
        f"{output / 'dataset.yaml'} --baseline --repeats 3`。\n",
        encoding="utf-8", newline="\n",
    )
    return metadata


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="抓取公开仓库已合并 PR 的 diff")
    parser.add_argument("--repo", required=True, help="owner/name")
    parser.add_argument("--limit", type=int, default=30, help="最终保留的 PR 数")
    parser.add_argument("--scan", type=int, default=90, help="最多扫描多少个 merged PR")
    parser.add_argument("--min-lines", type=int, default=3)
    parser.add_argument("--max-lines", type=int, default=150)
    parser.add_argument("--since", help="只取该日期之后合并的 PR，如 2026-01-01")
    parser.add_argument("--max-diff-bytes", type=int, default=MAX_DIFF_BYTES)
    parser.add_argument(
        "--source", choices=("auto", "api", "html"), default="auto",
        help="auto 先走 API，受限时回退 HTML；html 不消耗 API 配额",
    )
    parser.add_argument(
        "--out",
        help="输出目录；默认 reports/datasets/<owner>-<repo>",
    )
    args = parser.parse_args()
    repo = _parse_repo(args.repo)
    output = Path(args.out or f"reports/datasets/{repo.replace('/', '-')}")
    try:
        cases = fetch(
            repo, args.limit, output,
            scan_limit=max(args.scan, args.limit),
            min_lines=args.min_lines,
            max_lines=args.max_lines,
            since=args.since,
            max_diff_bytes=args.max_diff_bytes,
            source=args.source,
        )
    except RateLimitError as exc:
        raise SystemExit(str(exc)) from exc
    print(f"完成：{len(cases)} 个 PR 写入 {output}")


if __name__ == "__main__":
    main()