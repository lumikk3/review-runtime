from review_runtime.llm import LLMResponse
from review_runtime.models import Message
from review_runtime.runtime.context import (
    apply_budget,
    budget_level,
    count_tokens,
    should_summarize,
    watermark,
)
from review_runtime.runtime.store import ContentStore


class SummaryClient:
    def __init__(self) -> None:
        self.calls = []

    async def generate(self, messages, tools):
        self.calls.append((messages, tools))
        return LLMResponse("保留关键证据的压缩摘要", [], 0, 0)


def message(kind, tokens, step=0, content=None, pinned=False):
    return Message(
        role="tool" if kind == "observation" else "assistant",
        content=content or f"{kind}-{step}",
        tokens=tokens,
        kind=kind,
        pinned=pinned,
        step=step,
    )


def test_token_count_watermark_and_thresholds() -> None:
    assert count_tokens("hello world") == 2
    messages = [message("observation", 30), message("plan", 20)]
    assert watermark(messages, 100) == 0.5
    assert budget_level([message("observation", 69)], 100) == "normal"
    assert budget_level([message("observation", 70)], 100) == "soft"
    assert budget_level([message("observation", 90)], 100) == "soft"
    assert budget_level([message("observation", 91)], 100) == "hard"
    assert budget_level([message("observation", 100)], 100) == "overflow"
    assert should_summarize(1200) is False
    assert should_summarize(1201) is True


async def test_normal_budget_does_not_call_llm(tmp_path) -> None:
    client = SummaryClient()
    messages = [message("observation", 69, content="unchanged")]
    result = await apply_budget(messages, 100, ContentStore(tmp_path / "db"), client)
    assert result == messages
    assert result[0].content == "unchanged"
    assert client.calls == []


async def test_soft_budget_reports_summary_usage(tmp_path) -> None:
    store = ContentStore(tmp_path / "db")
    client = SummaryClient()
    captured = []

    large = message("observation", 1301, content="large original")
    result = await apply_budget(
        [large], 1500, store, client,
        on_response=lambda response, latency: captured.append(
            (response, latency)
        ),
    )

    assert len(client.calls) == 1
    assert len(captured) == 1
    assert captured[0][0].content == "保留关键证据的压缩摘要"
    assert captured[0][1] >= 0.0
    assert len(result) == 1 and result[0].kind == "observation"


async def test_soft_budget_compresses_only_large_observations(tmp_path) -> None:
    store = ContentStore(tmp_path / "db")
    client = SummaryClient()
    large = message("observation", 1301, content="large original")
    small = message("observation", 1200, content="small original")
    thought = message("thought", 1301, content="thought original")
    pinned = message("instruction", 100, pinned=True)
    result = await apply_budget(
        [pinned, large, small, thought], 5000, store, client
    )

    assert len(client.calls) == 1
    assert result[1].ref_id is not None
    assert store.get(result[1].ref_id) == "large original"
    assert len(result[1].content) <= 200
    assert result[1].kind == "observation"
    assert result[2].content == "small original"
    assert result[2].ref_id is None
    assert result[3].content == "thought original"
    assert result[0] is pinned


async def test_soft_budget_never_compresses_pinned_observation(tmp_path) -> None:
    client = SummaryClient()
    pinned = message("observation", 1400, content="keep", pinned=True)
    result = await apply_budget([pinned], 1800, ContentStore(tmp_path / "db"), client)
    assert result == [pinned]
    assert client.calls == []


async def test_hard_budget_summarizes_old_steps_and_keeps_recent_two(tmp_path) -> None:
    store = ContentStore(tmp_path / "db")
    client = SummaryClient()
    pinned = message("instruction", 100, step=0, content="pinned", pinned=True)
    old_observation = message("observation", 300, step=0, content="old observation")
    old_thought = message("thought", 300, step=1, content="old thought")
    recent_plan = message("plan", 300, step=2, content="recent plan")
    latest = message("observation", 300, step=3, content="latest observation")

    result = await apply_budget(
        [pinned, old_observation, old_thought, recent_plan, latest],
        1350,
        store,
        client,
    )

    assert len(client.calls) == 1
    assert pinned in result
    assert recent_plan in result
    assert latest in result
    assert old_observation not in result
    assert old_thought not in result
    summaries = [item for item in result if item.kind == "summary"]
    assert len(summaries) == 1
    assert summaries[0].pinned is True
    assert len(summaries[0].content) <= 200
    original = store.get(summaries[0].ref_id)
    assert "old observation" in original
    assert "old thought" in original


async def test_overflow_crops_by_priority_and_preserves_pinned(tmp_path) -> None:
    client = SummaryClient()
    instruction = message("instruction", 40, step=0, pinned=True)
    goal = message("goal", 20, step=0)
    observation = message("observation", 30, step=2)
    thought = message("thought", 30, step=1)
    plan = message("plan", 30, step=0)

    result = await apply_budget(
        [instruction, goal, observation, thought, plan],
        100,
        ContentStore(tmp_path / "db"),
        client,
    )

    assert instruction in result
    assert goal in result
    assert plan in result
    assert observation not in result
    assert thought not in result
    assert watermark(result, 100) < 1.0
    assert client.calls == []


async def test_overflow_with_only_pinned_messages_terminates(tmp_path) -> None:
    client = SummaryClient()
    messages = [message("instruction", 120, pinned=True)]
    result = await apply_budget(messages, 100, ContentStore(tmp_path / "db"), client)
    assert result == messages
    assert client.calls == []
