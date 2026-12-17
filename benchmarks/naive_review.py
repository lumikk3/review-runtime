"""一个故意最小化的 one-shot reviewer，用作横向对比的下界。

它只有一次模型调用：没有工具、没有多角色、没有预算、没有 trace、没有
Verifier、没有写操作门禁，也不做重试。把它和 review-runtime 放在同一模型、
同一数据集上跑，差值才是“运行时机制”的增量，而不是“有没有调用模型”的差值。
"""

from __future__ import annotations

import argparse
import json
import os
import re
from pathlib import Path
from typing import Any

import httpx

_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)
_SYSTEM = """你是代码评审者。阅读 unified diff，只报告有明确代码证据的问题。
输出 JSON：{"findings":[{"file":"...","line_start":1,"line_end":1,
"category":"bug|security|performance|style",
"severity":"blocker|major|minor|nit","evidence":"..."}]}。
没有问题时 findings 为空数组。不要输出 markdown 或解释文字。"""


def extract_json(content: str) -> dict[str, Any]:
    text = _FENCE.sub("", content.strip()).strip()
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end <= start:
        raise ValueError("模型输出里没有 JSON 对象")
    payload = json.loads(text[start:end + 1])
    if not isinstance(payload, dict) or not isinstance(payload.get("findings"), list):
        raise ValueError("模型输出不符合 findings 契约")
    return payload


def build_payload(diff: str, model: str) -> dict[str, Any]:
    return {
        "model": model,
        "messages": [
            {"role": "system", "content": _SYSTEM},
            {"role": "user", "content": f"评审以下 unified diff：\n{diff}"},
        ],
        "response_format": {"type": "json_object"},
        "temperature": 0,
    }


def review(diff: str, model: str, api_key: str, base_url: str) -> dict[str, Any]:
    response = httpx.post(
        f"{base_url.rstrip('/')}/chat/completions",
        headers={"Authorization": f"Bearer {api_key}"},
        json=build_payload(diff, model),
        timeout=120.0,
    )
    response.raise_for_status()
    content = response.json()["choices"][0]["message"]["content"]
    return extract_json(content)


def main() -> None:
    parser = argparse.ArgumentParser(description="最小 one-shot reviewer（对比下界）")
    parser.add_argument("--diff", required=True)
    parser.add_argument("--out", default="reports/naive.json")
    parser.add_argument("--model", default=os.getenv("LLM_MODEL", "gpt-4o-mini"))
    parser.add_argument(
        "--base-url",
        default=os.getenv("LLM_BASE_URL", "https://api.openai.com/v1"),
    )
    args = parser.parse_args()
    api_key = os.getenv("LLM_API_KEY", "").strip()
    if not api_key:
        raise SystemExit("需要设置 LLM_API_KEY 才能跑真实对比；回放数据不能冒充效果。")

    diff = Path(args.diff).read_text(encoding="utf-8")
    result = review(diff, args.model, api_key, args.base_url)
    output = Path(args.out)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(output)


if __name__ == "__main__":
    main()