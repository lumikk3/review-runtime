"""从公开 GitHub 仓库抓取已合并 PR 的 diff，生成待人工标注的数据集骨架。

只抓取公开数据；不会自动生成 labels，也不会为了改善分数修改标注。
默认输出到 reports/datasets/<owner>-<repo>/，避免把抓取结果误提交。

用法：
    python scripts/fetch_prs.py --repo pallets/flask --limit 30
    GITHUB_TOKEN=... python scripts/fetch_prs.py --repo owner/name --limit 30
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

API = "https://api.github.com"
MAX_DIFF_BYTES = 200_000


def _request(url: str, accept: str, token: str | None) -> tuple[int, bytes]:
    headers = {
        "Accept": accept,
        "User-Agent": "review-runtime-dataset-fetcher",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def _merged_prs(repo: str, limit: int, token: str | None) -> list[dict]:
    merged = []
    page = 1
    while len(merged) < limit and page <= 5:
        url = (
            f"{API}/repos/{repo}/pulls?state=closed&per_page=100&page={page}"
        )
        status, body = _request(url, "application/vnd.github+json", token)
        if status != 200:
            raise SystemExit(
                f"GitHub API 返回 {status}：{body[:300].decode('utf-8', 'replace')}"
            )
        payload = json.loads(body)
        if not payload:
            break
        merged.extend(item for item in payload if item.get("merged_at"))
        page += 1
    return merged[:limit]


def _parse_repo(value: str) -> str:
    parts = value.split("/")
    if len(parts) != 2 or not all(parts):
        raise SystemExit("--repo 必须是 owner/name 形式")
    return value


def fetch(repo: str, limit: int, output: Path) -> list[str]:
    token = os.getenv("GITHUB_TOKEN", "").strip() or None
    prs = _merged_prs(repo, limit, token)
    output.mkdir(parents=True, exist_ok=True)
    cases = []
    for index, pr in enumerate(prs, start=1):
        number = pr["number"]
        status, diff = _request(
            f"{API}/repos/{repo}/pulls/{number}",
            "application/vnd.github.v3.diff",
            token,
        )
        if status != 200:
            print(f"跳过 PR #{number}：diff 返回 {status}", file=sys.stderr)
            continue
        if len(diff) > MAX_DIFF_BYTES:
            print(f"跳过 PR #{number}：diff {len(diff)} 字节超过限制", file=sys.stderr)
            continue
        name = f"pr-{number}.diff"
        (output / name).write_bytes(diff)
        cases.append(
            f"  - case_id: pr-{number}\n"
            f"    diff_path: {name}\n"
            "    labels: []  # TODO: 人工标注 file/line_start/line_end/category/severity\n"
            "    is_negative: false\n"
        )
        print(f"[{index}/{len(prs)}] 已保存 PR #{number}（{pr['title'][:60]}）")
        time.sleep(0.2)
    dataset = (
        "# 由 scripts/fetch_prs.py 生成的骨架；labels 必须人工标注后才能用于评测。\n"
        "# 不要把未标注数据的结果当作真实评测结论。\n"
        "cases:\n" + "".join(cases)
    )
    (output / "dataset.yaml").write_text(dataset, encoding="utf-8")
    (output / "README.md").write_text(
        "# 真实 PR 数据集\n\n"
        "1. 逐条阅读 diff，把问题区间填入 `labels`。\n"
        "2. `category` 只能是 bug/security/performance/style。\n"
        "3. `severity` 只能是 blocker/major/minor/nit。\n"
        "4. 没有问题的 PR 设为 `is_negative: true` 且 `labels: []`。\n"
        "5. 标注完成后运行 `python scripts/evaluate.py --dataset "
        f"{output / 'dataset.yaml'} --baseline --repeats 3`。\n",
        encoding="utf-8",
    )
    return [case for case in cases]


def main() -> None:
    parser = argparse.ArgumentParser(description="抓取公开仓库已合并 PR 的 diff")
    parser.add_argument("--repo", required=True, help="owner/name")
    parser.add_argument("--limit", type=int, default=30)
    parser.add_argument(
        "--out",
        help="输出目录；默认 reports/datasets/<owner>-<repo>",
    )
    args = parser.parse_args()
    repo = _parse_repo(args.repo)
    output = Path(args.out or f"reports/datasets/{repo.replace('/', '-')}")
    cases = fetch(repo, args.limit, output)
    print(f"完成：{len(cases)} 个 PR 写入 {output}")


if __name__ == "__main__":
    main()