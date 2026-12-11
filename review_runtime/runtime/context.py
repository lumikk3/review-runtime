from __future__ import annotations

from dataclasses import replace
from functools import lru_cache

import tiktoken

from review_runtime.config import (
    COMPRESS_SUMMARY_CHARS,
    CROP_PRIORITY,
    PINNED_KINDS,
    SUMMARY_COST_TOKENS,
    SUMMARY_GAIN_FACTOR,
    WATERMARK_HARD,
    WATERMARK_OVERFLOW,
    WATERMARK_SOFT,
)
from review_runtime.llm import LLMClient
from review_runtime.models import Message
from review_runtime.runtime.store import ContentStore


@lru_cache(maxsize=1)
def _encoding():
    return tiktoken.get_encoding("o200k_base")


def count_tokens(text: str) -> int:
    return len(_encoding().encode(text))


def watermark(messages: list[Message], budget: int) -> float:
    return sum(message.tokens for message in messages) / budget


def should_summarize(size: int) -> bool:
    return size > SUMMARY_GAIN_FACTOR * SUMMARY_COST_TOKENS


def budget_level(messages: list[Message], budget: int) -> str:
    level = watermark(messages, budget)
    if level >= WATERMARK_OVERFLOW:
        return "overflow"
    if level > WATERMARK_HARD:
        return "hard"
    if level >= WATERMARK_SOFT:
        return "soft"
    return "normal"


def _is_pinned(message: Message) -> bool:
    return message.pinned or message.kind in PINNED_KINDS


async def _summarize(content: str, step: int, ref_id: str,
                     client: LLMClient) -> str:
    instruction = Message(
        role="system",
        content=(
            "将输入压缩为结构化中文摘要，保留文件、行号、错误码和关键证据。"
            "只输出摘要正文。"
        ),
        tokens=0,
        kind="instruction",
        pinned=True,
        step=step,
    )
    source = Message(
        role="user",
        content=content,
        tokens=count_tokens(content),
        kind="observation",
        step=step,
    )
    response = await client.generate([instruction, source], [])
    summary = (response.content or content).strip()
    prefix = f"[summary step={step}] "
    suffix = f"\nref_id={ref_id}"
    available = COMPRESS_SUMMARY_CHARS - len(prefix) - len(suffix)
    return prefix + summary[:available] + suffix


async def apply_budget(messages: list[Message], budget: int,
                       store: ContentStore, client: LLMClient) -> list[Message]:
    level = budget_level(messages, budget)
    if level == "normal":
        return list(messages)

    if level == "soft":
        compressed = []
        for message in messages:
            if (message.kind == "observation" and not _is_pinned(message)
                    and should_summarize(message.tokens)):
                ref_id = store.put(message.content)
                content = await _summarize(
                    message.content, message.step, ref_id, client
                )
                compressed.append(replace(
                    message,
                    content=content,
                    tokens=count_tokens(content),
                    ref_id=ref_id,
                ))
            else:
                compressed.append(message)
        return compressed

    if level == "hard":
        latest_step = max(message.step for message in messages)
        old_indices = {
            index for index, message in enumerate(messages)
            if not _is_pinned(message) and message.step < latest_step - 1
        }
        if not old_indices:
            return list(messages)
        original = "\n".join(
            f"step={messages[index].step} kind={messages[index].kind}\n"
            f"{messages[index].content}"
            for index in sorted(old_indices)
        )
        ref_id = store.put(original)
        content = await _summarize(original, latest_step, ref_id, client)
        summary = Message(
            role="assistant",
            content=content,
            tokens=count_tokens(content),
            kind="summary",
            pinned=True,
            ref_id=ref_id,
            step=latest_step,
        )
        result = []
        inserted = False
        for index, message in enumerate(messages):
            if index in old_indices:
                if not inserted:
                    result.append(summary)
                    inserted = True
            else:
                result.append(message)
        return result

    cropped = list(messages)
    while watermark(cropped, budget) >= WATERMARK_OVERFLOW:
        removed = False
        for kind in CROP_PRIORITY:
            candidates = [
                index for index, message in enumerate(cropped)
                if message.kind == kind and not _is_pinned(message)
            ]
            if candidates:
                oldest = min(candidates, key=lambda index: (cropped[index].step, index))
                del cropped[oldest]
                removed = True
                break
        if not removed:
            break
    return cropped
