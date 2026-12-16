from __future__ import annotations

import asyncio
import os
import re
import shutil
import tempfile
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from review_runtime.config import (
    SANDBOX_CPUS,
    SANDBOX_IMAGE,
    SANDBOX_MEMORY,
    SANDBOX_PIDS,
    SANDBOX_TIMEOUT_S,
)
from review_runtime.models import (
    Blackboard,
    Finding,
    RunState,
    ToolSpec,
)
from review_runtime.runtime.errors import error_result
from review_runtime.runtime.store import ContentStore
from review_runtime.runtime.tools import register


class GenerateTestParams(BaseModel):
    model_config = ConfigDict(extra="forbid")
    finding_id: str


class RunTestsParams(BaseModel):
    model_config = ConfigDict(extra="forbid")
    test_path: str


class PostReviewCommentParams(BaseModel):
    model_config = ConfigDict(extra="forbid")
    run_id: str
    dry_run: bool = True


def _as_comments(label: str, value: str) -> list[str]:
    lines = [line.strip() for line in value.strip().splitlines()] or [""]
    return [f"# {label}: {lines[0]}", *(f"# {line}" for line in lines[1:])]


def _test_identifier(finding: Finding) -> str:
    slug = re.sub(
        r"[^0-9a-zA-Z]+", "_", f"{finding.category}_{finding.file}_{finding.line_start}"
    )
    return f"test_{slug.strip('_').lower()}_regression"


def _test_draft(finding: Finding, identifier: str) -> str:
    header = [
        f'"""回归测试草稿：finding {finding.id}。',
        "",
        "由 review_runtime.generate_test 确定性生成，需人工补全复现步骤与断言。",
        '"""',
        "",
        "import pytest",
        "",
        f"# 文件: {finding.file}:{finding.line_start}-{finding.line_end}",
        f"# 类别: {finding.category}，严重度: {finding.severity}",
        *_as_comments("证据", finding.evidence),
        *_as_comments("触发条件", finding.trigger),
        *_as_comments("建议修复", finding.suggestion),
        "",
        "",
        f"def {identifier}():",
        f'    """复现 finding {finding.id} 的触发条件，并验证修复后不再发生。"""',
        "    pytest.fail(",
        '        "回归测试草稿尚未补全：依据上方证据编写复现步骤与断言"',
        "    )",
        "",
    ]
    return "\n".join(header)


async def generate_test(finding_id: str, state: RunState,
                        board: Blackboard, store: ContentStore):
    finding = next((item for item in board.findings if item.id == finding_id), None)
    if finding is None:
        return error_result(
            "NOT_FOUND",
            f"finding_id={finding_id} 不存在",
            "先确认黑板上已提交的 finding id",
        )
    identifier = _test_identifier(finding)
    draft = _test_draft(finding, identifier)
    ref_id = store.put(draft)
    return {
        "enabled": True,
        "finding_id": finding.id,
        "file": finding.file,
        "line_start": finding.line_start,
        "line_end": finding.line_end,
        "category": finding.category,
        "severity": finding.severity,
        "test_path": f"tests/review/{identifier}.py",
        "draft": draft,
        "ref_id": ref_id,
        "note": "草稿是确定性模板；run_tests 可传该 ref_id，也可传已落盘的测试文件路径",
    }


def _docker_executable() -> str | None:
    return shutil.which("docker")


def _sandbox_command(executable: str, directory: Path, filename: str) -> list[str]:
    image = os.getenv("REVIEW_DOCKER_IMAGE", SANDBOX_IMAGE)
    return [
        executable,
        "run",
        "--rm",
        "--network=none",
        "--read-only",
        "--tmpfs", "/tmp:rw,size=64m",
        "--cap-drop", "ALL",
        "--security-opt", "no-new-privileges",
        "--memory", SANDBOX_MEMORY,
        "--cpus", SANDBOX_CPUS,
        "--pids-limit", SANDBOX_PIDS,
        "-v", f"{directory}:/sandbox:ro",
        "-w", "/sandbox",
        image,
        "python", "-m", "pytest", "-q", "--no-header",
        "-p", "no:cacheprovider", filename,
    ]


async def _execute(command: list[str], timeout_s: float):
    process = await asyncio.create_subprocess_exec(
        *command,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, stderr = await asyncio.wait_for(
            process.communicate(), timeout=timeout_s
        )
    except asyncio.TimeoutError:
        process.kill()
        await process.communicate()
        return None, "", "", True
    return (
        process.returncode,
        stdout.decode("utf-8", errors="replace"),
        stderr.decode("utf-8", errors="replace"),
        False,
    )


_DAEMON_ERROR_MARKERS = (
    "error during connect",
    "Cannot connect to the Docker daemon",
    "dockerDesktopLinuxEngine",
)


def _is_daemon_error(stderr: str) -> bool:
    return any(marker in stderr for marker in _DAEMON_ERROR_MARKERS)


async def _run_sandbox(directory: Path, filename: str):
    executable = _docker_executable()
    if executable is None:
        return error_result(
            "NOT_FOUND",
            "未找到 docker 可执行文件",
            "安装 Docker 后重试，或改用本地测试流程",
        )
    code, stdout, stderr, timed_out = await _execute(
        _sandbox_command(executable, directory, filename), SANDBOX_TIMEOUT_S
    )
    if timed_out:
        return error_result(
            "TIMEOUT",
            f"测试沙箱超过 {SANDBOX_TIMEOUT_S}s 未返回",
            "缩短测试耗时后重试，或调整沙箱超时配置",
        )
    if code in (125, 126, 127) or _is_daemon_error(stderr):
        return error_result(
            "NOT_FOUND",
            (stderr.strip() or stdout.strip() or f"docker 退出码 {code}"),
            "确认 Docker daemon 可用且镜像可拉取，再重试",
        )
    if "No module named pytest" in stderr:
        return error_result(
            "NOT_FOUND",
            "沙箱镜像中没有 pytest，无法执行测试",
            "用 docker/sandbox.Dockerfile 构建镜像，或把 REVIEW_DOCKER_IMAGE 指向含 pytest 的镜像",
        )
    return {
        "passed": code == 0,
        "exit_code": code,
        "test": filename,
        "image": os.getenv("REVIEW_DOCKER_IMAGE", SANDBOX_IMAGE),
        "sandbox": {
            "network": "none",
            "read_only": True,
            "timeout_s": SANDBOX_TIMEOUT_S,
        },
        "stdout": stdout[-4000:],
        "stderr": stderr[-2000:],
    }


async def run_tests(test_path: str, state: RunState,
                    board: Blackboard, store: ContentStore):
    candidate = Path(test_path)
    draft = None
    temporary = None
    if candidate.is_file():
        resolved = candidate.resolve()
        allowed_roots = {
            Path.cwd().resolve(),
            Path(tempfile.gettempdir()).resolve(),
        }
        if not any(resolved.is_relative_to(root) for root in allowed_roots):
            return error_result(
                "PERMISSION_DENIED",
                f"test_path={test_path!r} 不在项目目录或临时目录内",
                "只允许运行项目内或当前进程临时目录中的测试文件",
            )
        if resolved.suffix != ".py":
            return error_result(
                "INVALID_ARG",
                f"test_path={test_path!r} 不是 .py 文件",
                "提供 pytest 可收集的 Python 测试文件",
            )
        directory = resolved.parent
        filename = resolved.name
    else:
        draft = store.get(test_path)
        if draft is None:
            return error_result(
                "NOT_FOUND",
                f"test_path={test_path!r} 既不是文件也不是草稿 ref_id",
                "先调用 generate_test 获取 ref_id，或提供存在的测试文件路径",
            )
        temporary = tempfile.TemporaryDirectory(prefix="review-sandbox-")
        directory = Path(temporary.name)
        filename = f"test_{test_path}.py"
        (directory / filename).write_text(draft, encoding="utf-8")
    try:
        return await _run_sandbox(directory, filename)
    finally:
        if temporary is not None:
            temporary.cleanup()


async def post_review_comment(run_id: str, dry_run: bool, state: RunState,
                              board: Blackboard, store: ContentStore):
    from review_runtime.publish.github import (
        PublishError,
        plan_comments,
        publish_report,
        resolve_pr,
        resolve_repo,
    )

    report = {
        "run_id": run_id,
        "group": "",
        "stop_reason": state.stop_reason or "",
        "findings": [finding.model_dump(mode="json") for finding in board.findings],
    }
    if dry_run:
        comments, stats = plan_comments(report)
        return {
            "run_id": run_id,
            "dry_run": True,
            "published": False,
            "preview": {
                "findings": report["findings"],
                "verdicts": [
                    verdict.model_dump(mode="json") for verdict in board.verdicts
                ],
                "conflicts": board.conflicts,
            },
            "plan": comments,
            "stats": stats,
            "message": "预览模式：未执行外部写操作",
        }

    try:
        result = publish_report(
            report,
            repo=resolve_repo(),
            pr=resolve_pr(),
            token=os.getenv("GITHUB_TOKEN", ""),
            dry_run=False,
        )
    except PublishError as exc:
        return error_result(
            "PERMISSION_DENIED",
            str(exc),
            "检查 GITHUB_TOKEN 是否有 pull-requests: write，以及 GITHUB_REPOSITORY 与 PR 编号是否可用",
        )
    return {
        "run_id": run_id,
        "dry_run": False,
        "published": bool(result.get("published")),
        "html_url": result.get("html_url"),
        "review_id": result.get("review_id"),
        "stats": result.get("stats"),
    }


def register_tools() -> None:
    register(ToolSpec(
        name="generate_test",
        description="仅为黑板上的 finding 生成确定性单测草稿并写入 ContentStore；草稿未补全断言，不能当作可运行回归测试；返回草稿、建议路径与 ref_id。",
        params=GenerateTestParams,
        risk="read",
        idempotent=True,
        allowed_roles=frozenset({"orchestrator"}),
    ), generate_test)
    register(ToolSpec(
        name="run_tests",
        description="需要执行已生成草稿或指定测试文件时使用；仅在 Docker 沙箱内只读挂载、无网络运行；运行前由运行时挂起为 NEEDS_HUMAN；返回结构化沙箱结果。",
        params=RunTestsParams,
        risk="write",
        # 测试文件内容可能变化，缓存旧结果会误导修复判断，因此不缓存。
        idempotent=False,
        allowed_roles=frozenset({"orchestrator"}),
        timeout_s=SANDBOX_TIMEOUT_S + 5.0,
    ), run_tests)
    register(ToolSpec(
        name="post_review_comment",
        description="报告完成后把结果发到 GitHub PR；dry_run=True 只返回预览与评论计划，"
                    "dry_run=False 才真正发评论（需要 GITHUB_TOKEN、GITHUB_REPOSITORY 与 PR 编号）；"
                    "默认只发 major 及以上。",
        params=PostReviewCommentParams,
        risk="destructive",
        idempotent=True,
        allowed_roles=frozenset({"orchestrator"}),
    ), post_review_comment)
