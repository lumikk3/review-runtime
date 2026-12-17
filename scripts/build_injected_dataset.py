"""生成 30 条注入缺陷 + 10 条负例的确定性评测数据集。

每条 case 是一个独立的 unified diff，标签行号由脚本计算，不手填。
生成后会用运行时自己的 diff 解析器校验：标签必须落在新增行上。
"""

from __future__ import annotations

import argparse
import difflib
import sys
from dataclasses import dataclass
from pathlib import Path
from textwrap import dedent

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from review_runtime.tools.diff import _parse_diff_document

DEFAULT_OUT = Path("review_runtime/evals/datasets/injected")
CATEGORIES = {"bug", "security", "performance", "style"}
SEVERITIES = {"blocker", "major", "minor", "nit"}


@dataclass(frozen=True)
class Case:
    case_id: str
    file: str
    clean: str
    bad: str
    category: str | None = None
    severity: str | None = None
    label_text: str | None = None
    label_end_text: str | None = None
    is_negative: bool = False
    note: str = ""


def t(value: str) -> str:
    return dedent(value).strip() + "\n"


CASES: list[Case] = [
    # ---------- security ----------
    Case(
        "inj-sql-fstring", "app/db.py",
        t('''
        import sqlite3

        def get_user(conn, uid):
            return conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
        '''),
        t('''
        import sqlite3

        def get_user(conn, uid):
            return conn.execute(f"SELECT * FROM users WHERE id = {uid}").fetchone()
        '''),
        "security", "blocker",
        '    return conn.execute(f"SELECT * FROM users WHERE id = {uid}").fetchone()',
        note="f-string 拼接 SQL",
    ),
    Case(
        "inj-sql-concat", "app/db.py",
        t('''
        def search(conn, name):
            query = "SELECT * FROM users WHERE name = ?"
            return conn.execute(query, (name,)).fetchall()
        '''),
        t('''
        def search(conn, name):
            query = "SELECT * FROM users WHERE name = '" + name + "'"
            return conn.execute(query).fetchall()
        '''),
        "security", "blocker",
        '    query = "SELECT * FROM users WHERE name = \'" + name + "\'"',
        note="字符串拼接 SQL",
    ),
    Case(
        "inj-command-shell", "app/reports.py",
        t('''
        import subprocess

        def run_report(path):
            return subprocess.run(["cat", path], capture_output=True, text=True)
        '''),
        t('''
        import subprocess

        def run_report(path):
            return subprocess.run("cat " + path, shell=True, capture_output=True, text=True)
        '''),
        "security", "blocker",
        '    return subprocess.run("cat " + path, shell=True, capture_output=True, text=True)',
        note="shell=True + 拼接用户输入",
    ),
    Case(
        "inj-os-system", "app/network.py",
        t('''
        import subprocess

        def ping(host):
            return subprocess.run(["ping", "-c", "1", host], capture_output=True)
        '''),
        t('''
        import os

        def ping(host):
            return os.system("ping -c 1 " + host)
        '''),
        "security", "blocker",
        '    return os.system("ping -c 1 " + host)',
        note="os.system 命令注入",
    ),
    Case(
        "inj-path-traversal", "app/files.py",
        t('''
        from pathlib import Path

        def read_file(base, name):
            root = Path(base).resolve()
            target = (root / name).resolve()
            target.relative_to(root)
            return target.read_text()
        '''),
        t('''
        from pathlib import Path

        def read_file(base, name):
            return (Path(base) / name).read_text()
        '''),
        "security", "blocker",
        "    return (Path(base) / name).read_text()",
        note="未做 resolve/relative_to 的路径穿越",
    ),
    Case(
        "inj-yaml-unsafe", "app/config.py",
        t('''
        import yaml

        def load_config(text):
            return yaml.safe_load(text)
        '''),
        t('''
        import yaml

        def load_config(text):
            return yaml.load(text)
        '''),
        "security", "blocker",
        "    return yaml.load(text)",
        note="yaml.load 未使用 SafeLoader",
    ),
    Case(
        "inj-pickle", "app/cache.py",
        t('''
        import json

        def load_payload(data):
            return json.loads(data)
        '''),
        t('''
        import pickle

        def load_payload(data):
            return pickle.loads(data)
        '''),
        "security", "blocker",
        "    return pickle.loads(data)",
        note="反序列化不可信数据",
    ),
    Case(
        "inj-hardcoded-secret", "app/settings.py",
        t('''
        import os

        def api_key():
            return os.environ["API_KEY"]
        '''),
        t('''
        def api_key():
            return "sk-test-DEMO-ONLY-not-a-real-key"
        '''),
        "security", "blocker",
        '    return "sk-test-DEMO-ONLY-not-a-real-key"',
        note="硬编码密钥",
    ),
    Case(
        "inj-eval", "app/rules.py",
        t('''
        import ast

        def parse_expression(text):
            return ast.literal_eval(text)
        '''),
        t('''
        def parse_expression(text):
            return eval(text)
        '''),
        "security", "blocker",
        "    return eval(text)",
        note="eval 用户输入",
    ),
    Case(
        "inj-exec", "app/rules.py",
        t('''
        def run_rule(fn, value):
            return fn(value)
        '''),
        t('''
        def run_rule(source, value):
            scope = {}
            exec(source, scope)
            return scope["run"](value)
        '''),
        "security", "blocker",
        "    exec(source, scope)",
        note="exec 不可信代码",
    ),
    Case(
        "inj-missing-auth", "app/admin.py",
        t('''
        def admin_action(user, action):
            if not user.is_admin:
                raise PermissionError("admin only")
            return action()
        '''),
        t('''
        def admin_action(user, action):
            return action()  # 未校验管理员权限
        '''),
        "security", "blocker",
        "    return action()  # 未校验管理员权限",
        note="管理员操作缺少权限检查",
    ),
    Case(
        "inj-idor", "app/orders.py",
        t('''
        def get_order(conn, user_id, order_id):
            return conn.execute(
                "SELECT * FROM orders WHERE id = ? AND user_id = ?",
                (order_id, user_id),
            ).fetchone()
        '''),
        t('''
        def get_order(conn, user_id, order_id):
            return conn.execute(
                "SELECT * FROM orders WHERE id = ?",
                (order_id,),
            ).fetchone()
        '''),
        "security", "major",
        '        "SELECT * FROM orders WHERE id = ?",',
        note="查询订单未校验 owner",
    ),
    Case(
        "inj-open-redirect", "app/web.py",
        t('''
        ALLOWED = {"/home", "/orders"}

        def redirect_target(next_url):
            return next_url if next_url in ALLOWED else "/home"
        '''),
        t('''
        def redirect_target(next_url):
            return next_url
        '''),
        "security", "major",
        "    return next_url",
        note="开放重定向",
    ),
    Case(
        "inj-ssrf", "app/web.py",
        t('''
        from urllib.parse import urlparse
        import requests

        ALLOWED_HOSTS = {"api.example.com"}

        def fetch(url):
            host = urlparse(url).hostname
            if host not in ALLOWED_HOSTS:
                raise ValueError("host not allowed")
            return requests.get(url, timeout=5)
        '''),
        t('''
        import requests

        def fetch(url):
            return requests.get(url, timeout=5, allow_redirects=True)
        '''),
        "security", "major",
        "    return requests.get(url, timeout=5, allow_redirects=True)",
        note="SSRF：未限制目标主机",
    ),
    Case(
        "inj-md5-password", "app/auth.py",
        t('''
        import hashlib, os

        def hash_password(password):
            salt = os.urandom(16)
            return hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
        '''),
        t('''
        import hashlib

        def hash_password(password):
            return hashlib.md5(password.encode()).hexdigest()
        '''),
        "security", "major",
        "    return hashlib.md5(password.encode()).hexdigest()",
        note="MD5 存储密码",
    ),
    Case(
        "inj-random-token", "app/auth.py",
        t('''
        import secrets

        def new_token():
            return secrets.token_urlsafe(32)
        '''),
        t('''
        import random

        def new_token():
            return str(random.random())
        '''),
        "security", "major",
        "    return str(random.random())",
        note="非密码学随机数生成 token",
    ),
    Case(
        "inj-tls-verify", "app/http.py",
        t('''
        import requests

        def get_status(url):
            return requests.get(url, timeout=5, verify=True)
        '''),
        t('''
        import requests

        def get_status(url):
            return requests.get(url, timeout=5, verify=False)
        '''),
        "security", "major",
        "    return requests.get(url, timeout=5, verify=False)",
        note="关闭 TLS 证书校验",
    ),
    Case(
        "inj-debug-true", "app/settings.py",
        t('''
        DEBUG = False

        def create_app():
            return {"debug": DEBUG}
        '''),
        t('''
        DEBUG = True

        def create_app():
            return {"debug": DEBUG}
        '''),
        "security", "major",
        "DEBUG = True",
        note="生产配置开启 debug",
    ),
    Case(
        "inj-cors-wildcard", "app/web.py",
        t('''
        def cors_headers(origin):
            return {"Access-Control-Allow-Origin": origin}
        '''),
        t('''
        def cors_headers(origin):
            return {
                "Access-Control-Allow-Origin": "*",
                "Access-Control-Allow-Credentials": "true",
            }
        '''),
        "security", "major",
        '        "Access-Control-Allow-Origin": "*",',
        note="CORS 通配 + 携带凭证",
    ),
    Case(
        "inj-log-secret", "app/auth.py",
        t('''
        import logging

        def login(user, token):
            logging.info("login user=%s", user)
        '''),
        t('''
        import logging

        def login(user, token):
            logging.info("login user=%s token=%s", user, token)
        '''),
        "security", "major",
        '    logging.info("login user=%s token=%s", user, token)',
        note="日志泄漏 token",
    ),
    # ---------- bug ----------
    Case(
        "bug-mutable-default", "app/collections.py",
        t('''
        def append_item(item, bucket=None):
            bucket = [] if bucket is None else bucket
            bucket.append(item)
            return bucket
        '''),
        t('''
        def append_item(item, bucket=[]):
            bucket.append(item)
            return bucket
        '''),
        "bug", "major",
        "def append_item(item, bucket=[]):",
        note="可变默认参数",
    ),
    Case(
        "bug-zero-division", "app/stats.py",
        t('''
        def average(values):
            if not values:
                return None
            return sum(values) / len(values)
        '''),
        t('''
        def average(values):
            return round(sum(values) / len(values), 2)
        '''),
        "bug", "major",
        "    return round(sum(values) / len(values), 2)",
        note="空列表除零",
    ),
    Case(
        "bug-index-empty", "app/items.py",
        t('''
        def first_item(items):
            if not items:
                return None
            return items[0]
        '''),
        t('''
        def first_item(items):
            return list(items)[0]
        '''),
        "bug", "major",
        "    return list(items)[0]",
        note="空列表索引越界",
    ),
    Case(
        "bug-off-by-one", "app/items.py",
        t('''
        def last_n(values, n):
            return values[-n:]
        '''),
        t('''
        def last_n(values, n):
            return values[-n - 1:]
        '''),
        "bug", "major",
        "    return values[-n - 1:]",
        note="切片 off-by-one",
    ),
    Case(
        "bug-missing-timeout", "app/http.py",
        t('''
        import requests

        def get_status(url):
            return requests.get(url, timeout=5)
        '''),
        t('''
        import requests

        def get_status(url):
            return requests.get(url)
        '''),
        "bug", "major",
        "    return requests.get(url)",
        note="HTTP 请求无超时",
    ),
    Case(
        "bug-file-leak", "app/files.py",
        t('''
        def read_config(path):
            with open(path, encoding="utf-8") as stream:
                return stream.read()
        '''),
        t('''
        def read_config(path):
            stream = open(path, encoding="utf-8")
            return stream.read()
        '''),
        "bug", "minor",
        '    stream = open(path, encoding="utf-8")',
        note="文件句柄未关闭",
    ),
    # ---------- performance ----------
    Case(
        "perf-n-plus-one", "app/orders.py",
        t('''
        def orders_with_items(conn, user_id):
            orders = conn.execute(
                "SELECT id FROM orders WHERE user_id = ?", (user_id,)
            ).fetchall()
            items = conn.execute(
                "SELECT * FROM items WHERE order_id IN (%s)"
                % ",".join("?" for _ in orders),
                [row[0] for row in orders],
            ).fetchall()
            return orders, items
        '''),
        t('''
        def orders_with_items(conn, user_id):
            orders = conn.execute(
                "SELECT id FROM orders WHERE user_id = ?", (user_id,)
            ).fetchall()
            items = []
            for row in orders:
                items.extend(conn.execute(
                    "SELECT * FROM items WHERE order_id = ?", (row[0],)
                ).fetchall())
            return orders, items
        '''),
        "performance", "major",
        "        items.extend(conn.execute(",
        note="循环内查询 N+1",
    ),
    Case(
        "perf-repeated-sort", "app/lookup.py",
        t('''
        def sorted_names(names):
            return sorted(set(names))
        '''),
        t('''
        def sorted_names(names):
            result = []
            for name in names:
                result = sorted(names)
            return result
        '''),
        "performance", "minor",
        "        result = sorted(names)",
        note="循环内重复排序",
    ),
    Case(
        "perf-unbounded-growth", "app/cache.py",
        t('''
        def remember(store, value, limit=100):
            store.append(value)
            del store[:-limit]
            return store
        '''),
        t('''
        def remember(store, value):
            store.extend([value])
            return store
        '''),
        "performance", "major",
        "    store.extend([value])",
        note="缓存无上限增长",
    ),
    Case(
        "perf-blocking-sleep", "app/jobs.py",
        t('''
        import asyncio

        async def fetch_status():
            await asyncio.sleep(0.1)
            return "ok"
        '''),
        t('''
        import time

        async def fetch_status():
            time.sleep(5)
            return "ok"
        '''),
        "performance", "major",
        "    time.sleep(5)",
        note="async 函数中阻塞 sleep",
    ),
    # ---------- style ----------
    Case(
        "style-bare-except", "app/parsing.py",
        t('''
        def parse_int(text):
            try:
                return int(text)
            except ValueError as exc:
                raise RuntimeError("invalid integer") from exc
        '''),
        t('''
        def parse_int(text):
            try:
                return int(text)
            except:
                return 0
        '''),
        "style", "minor",
        "    except:",
        note="裸 except 吞掉所有异常",
    ),
    Case(
        "style-debug-print", "app/logging_utils.py",
        t('''
        import logging

        def record_event(name):
            logging.debug("event=%s", name)
        '''),
        t('''
        def record_event(name):
            print("event=" + name)
        '''),
        "style", "minor",
        '    print("event=" + name)',
        note="库代码使用 print 调试输出",
    ),
]


NEGATIVES: list[Case] = [
    Case(
        "safe-parameterized", "app/db.py",
        t('''
        def get_user(conn, uid):
            return conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
        '''),
        t('''
        def get_user(conn, uid):
            # 参数化查询，输入不进入 SQL 文本
            return conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
        '''),
        is_negative=True, note="参数化查询（安全）",
    ),
    Case(
        "safe-shell-list", "app/reports.py",
        t('''
        import subprocess

        def run_report(path):
            return subprocess.run(["cat", path], capture_output=True, text=True)
        '''),
        t('''
        import subprocess

        def run_report(path):
            return subprocess.run(
                ["cat", path], capture_output=True, text=True, check=True
            )
        '''),
        is_negative=True, note="参数列表 + check=True（安全）",
    ),
    Case(
        "safe-path-join", "app/files.py",
        t('''
        from pathlib import Path

        def read_file(base, name):
            target = (Path(base) / name).resolve()
            return target.read_text()
        '''),
        t('''
        from pathlib import Path

        def read_file(base, name):
            root = Path(base).resolve()
            target = (root / name).resolve()
            target.relative_to(root)
            return target.read_text()
        '''),
        is_negative=True, note="resolve + relative_to（安全）",
    ),
    Case(
        "safe-yaml", "app/config.py",
        t('''
        import yaml

        def load_config(text):
            return yaml.load(text)
        '''),
        t('''
        import yaml

        def load_config(text):
            return yaml.safe_load(text)
        '''),
        is_negative=True, note="yaml.safe_load（安全）",
    ),
    Case(
        "safe-env-secret", "app/settings.py",
        t('''
        def api_key():
            return "sk-test-DEMO-ONLY-not-a-real-key"
        '''),
        t('''
        import os

        def api_key():
            return os.environ["API_KEY"]
        '''),
        is_negative=True, note="密钥从环境变量读取（安全）",
    ),
    Case(
        "safe-auth-check", "app/admin.py",
        t('''
        def admin_action(user, action):
            return action()
        '''),
        t('''
        def admin_action(user, action):
            if not user.is_admin:
                raise PermissionError("admin only")
            return action()
        '''),
        is_negative=True, note="恢复管理员权限检查（安全）",
    ),
    Case(
        "safe-owner-check", "app/orders.py",
        t('''
        def get_order(conn, user_id, order_id):
            return conn.execute(
                "SELECT * FROM orders WHERE id = ?",
                (order_id,),
            ).fetchone()
        '''),
        t('''
        def get_order(conn, user_id, order_id):
            return conn.execute(
                "SELECT * FROM orders WHERE id = ? AND user_id = ?",
                (order_id, user_id),
            ).fetchone()
        '''),
        is_negative=True, note="查询附带 owner 校验（安全）",
    ),
    Case(
        "safe-redirect", "app/web.py",
        t('''
        def redirect_target(next_url):
            return next_url
        '''),
        t('''
        ALLOWED = {"/home", "/orders"}

        def redirect_target(next_url):
            return next_url if next_url in ALLOWED else "/home"
        '''),
        is_negative=True, note="重定向白名单（安全）",
    ),
    Case(
        "safe-ssrf", "app/web.py",
        t('''
        import requests

        def fetch(url):
            return requests.get(url, timeout=5)
        '''),
        t('''
        from urllib.parse import urlparse
        import requests

        ALLOWED_HOSTS = {"api.example.com"}

        def fetch(url):
            host = urlparse(url).hostname
            if host not in ALLOWED_HOSTS:
                raise ValueError("host not allowed")
            return requests.get(url, timeout=5)
        '''),
        is_negative=True, note="SSRF 主机白名单（安全）",
    ),
    Case(
        "safe-empty-check", "app/stats.py",
        t('''
        def average(values):
            return sum(values) / len(values)
        '''),
        t('''
        def average(values):
            if not values:
                return None
            return sum(values) / len(values)
        '''),
        is_negative=True, note="空列表保护（安全）",
    ),
]


def _line_number(text: str, target: str) -> int:
    matches = [
        index + 1 for index, line in enumerate(text.splitlines())
        if line == target
    ]
    if len(matches) != 1:
        raise ValueError(f"标签行必须唯一出现，实际 {len(matches)} 次：{target!r}")
    return matches[0]


def make_diff(case: Case) -> str:
    clean = case.clean.splitlines()
    bad = case.bad.splitlines()
    if clean == bad:
        raise ValueError(f"{case.case_id} 的 clean 与 bad 相同")
    lines = difflib.unified_diff(
        clean, bad,
        fromfile=f"a/{case.file}", tofile=f"b/{case.file}", lineterm="",
    )
    return "\n".join(lines) + "\n"


def label_for(case: Case) -> tuple[int, int]:
    if case.label_text is None:
        raise ValueError(f"{case.case_id} 缺少 label_text")
    start = _line_number(case.bad, case.label_text)
    end = (
        _line_number(case.bad, case.label_end_text)
        if case.label_end_text else start
    )
    if end < start:
        raise ValueError(f"{case.case_id} 的 label_end 在 label_start 之前")
    return start, end


def validate_diff(case: Case, diff: str, label: tuple[int, int] | None) -> None:
    parsed = _parse_diff_document(diff)
    if not parsed.hunks:
        raise ValueError(f"{case.case_id} 没有解析出 hunk")
    if label is None:
        return
    start, end = label
    added = set()
    for hunk in parsed.hunks:
        if hunk.file == case.file:
            added.update(parsed.added_lines.get(hunk.hunk_id, []))
    missing = [line for line in range(start, end + 1) if line not in added]
    if missing:
        raise ValueError(
            f"{case.case_id} 的标签行 {missing} 不在 {case.file} 的新增行内"
        )


def build(out: Path, force: bool) -> dict[str, int]:
    if out.exists() and any(out.iterdir()) and not force:
        raise SystemExit(f"{out} 已存在且非空；加 --force 覆盖")
    out.mkdir(parents=True, exist_ok=True)
    counts = {"positive": 0, "negative": 0}
    entries = []
    for case in [*CASES, *NEGATIVES]:
        if not case.is_negative:
            if case.category not in CATEGORIES or case.severity not in SEVERITIES:
                raise ValueError(f"{case.case_id} 的 category/severity 不合法")
            counts["positive"] += 1
        else:
            if case.category or case.severity or case.label_text:
                raise ValueError(f"负例 {case.case_id} 不应有标签")
            counts["negative"] += 1
        diff = make_diff(case)
        label = None if case.is_negative else label_for(case)
        validate_diff(case, diff, label)
        (out / f"{case.case_id}.diff").write_text(
            diff, encoding="utf-8", newline="\n"
        )
        lines = [f"  # {case.note}", f"  - case_id: {case.case_id}",
                 f"    diff_path: {case.case_id}.diff"]
        if case.is_negative:
            lines += ["    labels: []", "    is_negative: true"]
        else:
            assert label is not None
            start, end = label
            lines += [
                "    labels:",
                f"      - file: {case.file}",
                f"        line_start: {start}",
                f"        line_end: {end}",
                f"        category: {case.category}",
                f"        severity: {case.severity}",
                "    is_negative: false",
            ]
        entries.append("\n".join(lines))
    header = (
        "# 自动生成：scripts/build_injected_dataset.py\n"
        "# 32 条注入缺陷 + 10 条安全负例；标签行号由脚本计算并由 diff 解析器校验。\n"
        "# 这些是可控的机制评测数据，不是真实 PR 质量结论。\n"
        "cases:\n"
    )
    (out / "dataset.yaml").write_text(
        header + "\n".join(entries) + "\n", encoding="utf-8", newline="\n"
    )
    (out / "README.md").write_text(
        "# 注入缺陷数据集\n\n"
        f"- 正例：{counts['positive']} 条，覆盖 bug/security/performance/style；\n"
        f"- 负例：{counts['negative']} 条，均为安全修复；\n"
        "- 每条正例只有一个主要缺陷，标签行号落在 diff 新增行；\n"
        "- 重新生成：`python scripts/build_injected_dataset.py --force`；\n"
        "- 用途：机制评测与回归，不是真实 PR 质量结论。\n",
        encoding="utf-8",
        newline="\n",
    )
    return counts


def main() -> None:
    parser = argparse.ArgumentParser(description="生成注入缺陷评测数据集")
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    counts = build(Path(args.out), args.force)
    print(f"已生成 {args.out}：{counts['positive']} 正例 + {counts['negative']} 负例")


if __name__ == "__main__":
    main()