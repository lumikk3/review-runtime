"""只读本地控制台服务：静态页面 + /api/bundle 实时数据。"""

from __future__ import annotations

import argparse
import json
import threading
import webbrowser
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import ClassVar
from urllib.parse import urlparse

from .bundle import build_bundle

PACKAGE_STATIC_DIR = Path(__file__).resolve().parent / "static"
STATIC_ASSET_NAMES = ("index.html", "styles.css", "app.js")


def default_web_dir() -> Path:
    """控制台静态资源只保留包内一份，避免源码与发布副本漂移。"""
    index = PACKAGE_STATIC_DIR / "index.html"
    if not index.exists():
        raise FileNotFoundError(f"控制台静态资源缺失：{index}")
    return PACKAGE_STATIC_DIR


def copy_static_assets(target_dir: str | Path) -> Path:
    """把控制台 HTML/CSS/JS 复制到导出目录，使 artifact 解压后可直接打开。"""
    import shutil

    source = default_web_dir()
    target = Path(target_dir)
    target.mkdir(parents=True, exist_ok=True)
    for name in STATIC_ASSET_NAMES:
        source_file = source / name
        if not source_file.exists():
            raise FileNotFoundError(f"控制台静态资源缺失：{source_file}")
        shutil.copy2(source_file, target / name)
    return target


DEFAULT_WEB_DIR = default_web_dir()


class DashboardHandler(SimpleHTTPRequestHandler):
    roots: ClassVar[list[Path]] = []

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

    def do_GET(self) -> None:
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
          web_dir: str | Path | None = None, open_browser: bool = True,
          host: str = "127.0.0.1") -> None:
    resolved_roots = [Path(root).resolve() for root in roots] or [Path.cwd()]
    directory = Path(web_dir).resolve() if web_dir else DEFAULT_WEB_DIR
    if not (directory / "index.html").exists():
        raise SystemExit(f"控制台页面不存在：{directory / 'index.html'}")

    handler = partial(DashboardHandler, web_dir=directory)
    DashboardHandler.roots = resolved_roots
    server = ThreadingHTTPServer((host, port), handler)
    url = f"http://{host}:{port}/"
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
    serve_parser.add_argument(
        "--host", default="127.0.0.1",
        help="监听地址；容器内使用 0.0.0.0，默认仅回环",
    )
    serve_parser.add_argument("--root", action="append", default=[],
                              help="要扫描的项目根目录，可重复")
    serve_parser.add_argument("--web-dir", default=None)
    serve_parser.add_argument("--no-open", action="store_true")

    export_parser = sub.add_parser("export", help="导出静态 bundle")
    export_parser.add_argument("--root", action="append", default=[])
    export_parser.add_argument(
        "--out", default=str(Path.cwd() / "review-site" / "bundle.json"),
        help="输出路径（同时生成同名 .js）",
    )
    export_parser.add_argument(
        "--copy-assets", action="store_true",
        help="同时复制控制台 HTML/CSS/JS 到输出目录，生成可直接打开的静态站点",
    )

    args = parser.parse_args(argv)
    roots = args.root or [Path.cwd()]

    if args.command == "export":
        from .bundle import write_bundle
        out = write_bundle(roots, args.out)
        print(f"已导出：{out}")
        print(f"静态数据：{out.with_suffix('.js')}")
        if args.copy_assets:
            site_dir = copy_static_assets(out.parent)
            print(f"控制台站点：{site_dir / 'index.html'}")
    else:
        serve(
            roots,
            port=getattr(args, "port", 8765),
            web_dir=getattr(args, "web_dir", None),
            open_browser=not getattr(args, "no_open", False),
            host=getattr(args, "host", "127.0.0.1"),
        )


if __name__ == "__main__":
    main()
