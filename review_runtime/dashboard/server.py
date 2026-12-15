"""只读本地控制台服务：静态页面 + /api/bundle 实时数据。"""

from __future__ import annotations

import argparse
import json
import threading
import webbrowser
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from .bundle import build_bundle

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_WEB_DIR = PROJECT_ROOT / "docs" / "console"


class DashboardHandler(SimpleHTTPRequestHandler):
    roots: list[Path] = []

    def __init__(self, *args, web_dir: Path, **kwargs):
        super().__init__(*args, directory=str(web_dir), **kwargs)

    def log_message(self, fmt: str, *args) -> None:  # 安静一点
        return

    def _send_json(self, payload, status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if path == "/api/health":
            self._send_json({"ok": True, "roots": [str(p) for p in self.roots]})
            return
        if path == "/api/bundle":
            try:
                self._send_json(build_bundle(self.roots))
            except Exception as exc:  # 服务不能因为单个坏文件挂掉
                self._send_json(
                    {"error": f"{type(exc).__name__}: {exc}"}, status=500
                )
            return
        if path == "/" or path == "":
            self.path = "/index.html"
        super().do_GET()


def serve(roots: list[str | Path], port: int = 8765,
          web_dir: str | Path | None = None, open_browser: bool = True) -> None:
    resolved_roots = [Path(root).resolve() for root in roots] or [Path.cwd()]
    directory = Path(web_dir).resolve() if web_dir else DEFAULT_WEB_DIR
    if not (directory / "index.html").exists():
        raise SystemExit(f"控制台页面不存在：{directory / 'index.html'}")

    handler = partial(DashboardHandler, web_dir=directory)
    DashboardHandler.roots = resolved_roots
    server = ThreadingHTTPServer(("127.0.0.1", port), handler)
    url = f"http://127.0.0.1:{port}/"
    print(f"review-runtime 控制台：{url}")
    print("数据目录：")
    for root in resolved_roots:
        print(f"  - {root}")
    print("按 Ctrl+C 停止。")
    if open_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止。")
    finally:
        server.server_close()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="review_runtime.dashboard")
    sub = parser.add_subparsers(dest="command")

    serve_parser = sub.add_parser("serve", help="启动本地只读控制台")
    serve_parser.add_argument("--port", type=int, default=8765)
    serve_parser.add_argument("--root", action="append", default=[],
                              help="要扫描的项目根目录，可重复")
    serve_parser.add_argument("--web-dir", default=None)
    serve_parser.add_argument("--no-open", action="store_true")

    export_parser = sub.add_parser("export", help="导出静态 bundle")
    export_parser.add_argument("--root", action="append", default=[])
    export_parser.add_argument(
        "--out", default=str(DEFAULT_WEB_DIR / "bundle.json"),
        help="输出路径（同时生成同名 .js）",
    )

    args = parser.parse_args(argv)
    roots = args.root or [Path.cwd()]

    if args.command == "export":
        from .bundle import write_bundle
        out = write_bundle(roots, args.out)
        print(f"已导出：{out}")
        print(f"静态数据：{out.with_suffix('.js')}")
    else:
        serve(
            roots,
            port=getattr(args, "port", 8765),
            web_dir=getattr(args, "web_dir", None),
            open_browser=not getattr(args, "no_open", False),
        )


if __name__ == "__main__":
    main()
