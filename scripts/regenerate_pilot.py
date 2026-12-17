"""用当前代码和真实模型重新生成 pilot 报告。

脚本只接受 live 运行：没有 API key 或运行被回放客户端接管时直接失败，
避免把 replay 产物写进 real_pilot。
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PILOT = ROOT / "review_runtime/evals/real_pilot"
DEFAULT_ENV = ROOT / "review_runtime.local.env"


def _load_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def _api_key(env_file: Path) -> str:
    key = os.getenv("LLM_API_KEY", "").strip()
    if key:
        return key
    return _load_env_file(env_file).get("LLM_API_KEY", "").strip()


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="重新生成 real pilot 报告")
    parser.add_argument("--group", default="B")
    parser.add_argument("--env-file", default=str(DEFAULT_ENV))
    parser.add_argument("--force", action="store_true", help="覆盖已有 report-b.json")
    args = parser.parse_args()

    key = _api_key(Path(args.env_file))
    if not key:
        raise SystemExit(
            "没有 LLM_API_KEY；请先在本机设置，或写入 review_runtime.local.env。"
            "没有真实模型调用时不能重新生成 pilot。"
        )
    if not (PILOT / "pr.diff").is_file():
        raise SystemExit(f"找不到 pilot diff：{PILOT / 'pr.diff'}")
    target = PILOT / f"report-{args.group.lower()}.json"
    if target.exists() and not args.force:
        raise SystemExit(f"{target.name} 已存在；确认要覆盖时加 --force。")

    env = os.environ.copy()
    env["LLM_API_KEY"] = key
    env["PYTHONIOENCODING"] = "utf-8"
    file_values = _load_env_file(Path(args.env_file))
    for name in ("LLM_MODEL", "LLM_BASE_URL", "LLM_MODEL_VERIFIER"):
        if not env.get(name, "").strip() and file_values.get(name):
            env[name] = file_values[name]
    env["PYTHONPATH"] = os.pathsep.join(
        item for item in (str(ROOT), env.get("PYTHONPATH", "")) if item
    )

    with tempfile.TemporaryDirectory(prefix="review-pilot-") as tmp:
        work = Path(tmp)
        result = subprocess.run(
            [
                sys.executable, "-m", "review_runtime.cli", "review",
                "--diff", str(PILOT / "pr.diff"),
                "--group", args.group,
                "--data-dir", str(work / "data"),
            ],
            cwd=work,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        if result.returncode != 0:
            print(result.stdout[-2000:], file=sys.stderr)
            print(result.stderr[-2000:], file=sys.stderr)
            raise SystemExit(f"评审失败，退出码 {result.returncode}")

        report = json.loads(result.stdout)
        metadata = report.get("metadata") or {}
        if metadata.get("evaluation_mode") != "live":
            raise SystemExit(
                "这次运行不是 live；拒绝写入 pilot，以免把回放数据当真实结果。"
            )
        if not metadata.get("model"):
            raise SystemExit("报告缺少 model 元数据；拒绝写入 pilot。")

        run_id = report["run_id"]
        json_source = work / "reports" / f"{run_id}.json"
        md_source = work / "reports" / f"{run_id}.md"
        if not json_source.is_file():
            raise SystemExit(f"CLI 没有生成报告：{json_source}")

        if report.get("stop_reason") != "completed":
            failed_dir = (
                PILOT / "failed-runs"
                / f"{metadata.get('generated_at', 'unknown').replace(':', '-')}"
                f"-{report.get('stop_reason', 'unknown')}"
            )
            failed_dir.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(json_source, failed_dir / "report.json")
            if md_source.is_file():
                shutil.copyfile(md_source, failed_dir / "report.md")
            traces = work / "data" / "traces"
            if traces.is_dir():
                shutil.copytree(traces, failed_dir / "traces", dirs_exist_ok=True)
            raise SystemExit(
                f"运行未完成（{report.get('stop_reason')}），未覆盖 pilot；"
                f"失败产物保留在 {failed_dir}。"
            )

        shutil.copyfile(json_source, target)
        shutil.copyfile(md_source, PILOT / f"report-{args.group.lower()}.md")
        provenance = {
            "schema_version": 1,
            "status": "live",
            "run_id": run_id,
            "group": args.group,
            "report": target.name,
            "metadata": metadata,
        }
        (PILOT / "provenance.json").write_text(
            json.dumps(provenance, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        print(
            f"已生成 {target.name}：model={metadata['model']} "
            f"prompt={metadata.get('prompt_version')} "
            f"git={str(metadata.get('git_sha'))[:12]}"
        )


if __name__ == "__main__":
    main()