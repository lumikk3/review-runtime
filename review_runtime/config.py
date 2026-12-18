from dataclasses import dataclass

PYTHON_MIN = "3.11"

# prompt 变更后必须手动递增；评测结果会记录该版本，便于回归对比。
PROMPT_VERSION = "2026-12-18-r1"

TOKEN_BUDGET = 32_000
MAX_STEPS = 20
CONCURRENCY = 3

WATERMARK_SOFT = 0.70
WATERMARK_HARD = 0.90
WATERMARK_OVERFLOW = 1.00

SUMMARY_COST_TOKENS = 300
SUMMARY_GAIN_FACTOR = 4
COMPRESS_SUMMARY_CHARS = 200
RESULT_TRUNCATE_TOKENS = 2_000
MAX_RESULT_CHARS = 32_000
FILE_CONTEXT_LINES = 5

STUCK_WINDOW = 3
BACKOFF_S = (0.5, 1.0, 2.0)
TOOL_TIMEOUT_S = 10.0

CONFIDENCE_THRESHOLD = 0.60
DEDUP_IOU_THRESHOLD = 0.50

CROP_PRIORITY = ("observation", "thought", "plan")
PINNED_KINDS = frozenset({"instruction", "goal", "decision", "summary"})

MAX_STEPS_PER_ROLE = 8
VERIFIER_MAX_STEPS = 4
# 软上限：允许当前步骤完成后再停，避免截断已经开始的工具调用。
TEST_AUDITOR_TOKEN_BUDGET = 40_000

SANDBOX_TIMEOUT_S = 60.0
SANDBOX_IMAGE = "review-runtime-sandbox:py312"
SANDBOX_MEMORY = "256m"
SANDBOX_CPUS = "1"
SANDBOX_PIDS = "128"


@dataclass(frozen=True)
class Config:
    token_budget: int = TOKEN_BUDGET
    max_steps: int = MAX_STEPS
    group: str = "A"
    llm_model: str = "gpt-4o-mini"
    precision_mode: bool = False
    test_auditor: bool = False
    test_auditor_token_budget: int | None = None


GROUP_CONFIGS: dict[str, dict[str, bool | int | None]] = {
    "A": {
        "multi_role": False, "context_budget": False,
        "self_review_rounds": 0, "verifier_independent": None,
    },
    "B": {
        "multi_role": False, "context_budget": True,
        "self_review_rounds": 0, "verifier_independent": None,
    },
    "C": {
        "multi_role": False, "context_budget": True,
        "self_review_rounds": 2, "verifier_independent": None,
    },
    "D": {
        "multi_role": True, "context_budget": True,
        "self_review_rounds": 0, "verifier_independent": True,
        "token_budget": 300_000, "max_steps": 48,
    },
    "Dprime": {
        "multi_role": True, "context_budget": True,
        "self_review_rounds": 0, "verifier_independent": False,
        "token_budget": 300_000, "max_steps": 48,
    },
    # 精度消融组：与 D 相同的多角色与预算，只增加运行时输出过滤和测试审查角色。
    "Dprecision": {
        "multi_role": True, "context_budget": True,
        "self_review_rounds": 0, "verifier_independent": True,
        "token_budget": 300_000, "max_steps": 48,
        "precision_mode": True, "test_auditor": True,
        "test_auditor_token_budget": TEST_AUDITOR_TOKEN_BUDGET,
    },
}


def config_for_group(group: str, *, live: bool = True) -> Config:
    """按 GROUP_CONFIGS 构造运行配置；回放模式不启用 live 专属能力。"""
    values = GROUP_CONFIGS[group]
    role_budget = values.get("test_auditor_token_budget")
    return Config(
        group=group,
        precision_mode=bool(values.get("precision_mode")) and live,
        test_auditor=bool(values.get("test_auditor")) and live,
        test_auditor_token_budget=(
            int(role_budget) if role_budget is not None and live else None
        ),
    )
