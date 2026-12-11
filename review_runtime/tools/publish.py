from pydantic import BaseModel, ConfigDict

from review_runtime.models import Blackboard, RunState, ToolSpec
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


async def generate_test(finding_id: str, state: RunState,
                        board: Blackboard, store: ContentStore):
    return {
        "enabled": False,
        "finding_id": finding_id,
        "message": "测试生成仅在 Phase 5 启用，本次未生成测试",
    }


async def run_tests(test_path: str, state: RunState,
                    board: Blackboard, store: ContentStore):
    return {
        "enabled": False,
        "test_path": test_path,
        "dry_run": True,
        "message": "Docker 沙箱仅在 Phase 5 启用，本次未执行测试",
    }


async def post_review_comment(run_id: str, dry_run: bool, state: RunState,
                              board: Blackboard, store: ContentStore):
    return {
        "run_id": run_id,
        "dry_run": dry_run,
        "published": False,
        "preview": {
            "findings": [finding.model_dump(mode="json") for finding in board.findings],
            "verdicts": [verdict.model_dump(mode="json") for verdict in board.verdicts],
            "conflicts": board.conflicts,
        },
        "message": "仅生成预览，未执行外部写操作",
    }


def register_tools() -> None:
    register(ToolSpec(
        name="generate_test",
        description="仅 Phase 5 为 finding 生成单测草稿；主线阶段不要调用；当前返回未启用状态。",
        params=GenerateTestParams,
        risk="read",
        idempotent=True,
        allowed_roles=frozenset({"orchestrator"}),
    ), generate_test)
    register(ToolSpec(
        name="run_tests",
        description="仅 Phase 5 在 Docker 沙箱运行测试；主线阶段不要调用；当前返回 dry_run 未启用状态。",
        params=RunTestsParams,
        risk="write",
        idempotent=True,
        allowed_roles=frozenset({"orchestrator"}),
    ), run_tests)
    register(ToolSpec(
        name="post_review_comment",
        description="报告完成后生成发布预览；需要真实外部写入时不要使用当前预览实现；默认 dry_run=True 并返回将发布内容。",
        params=PostReviewCommentParams,
        risk="destructive",
        idempotent=True,
        allowed_roles=frozenset({"orchestrator"}),
    ), post_review_comment)
