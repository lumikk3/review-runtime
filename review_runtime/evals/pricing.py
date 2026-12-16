"""模型单价配置：成本必须由使用者显式提供，不能写死成某个模型的账单。"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

import yaml

DEFAULT_MODEL = "gpt-4o-mini"
DEFAULT_PRICING_PATH = Path(__file__).with_name("pricing.yaml")


@dataclass(frozen=True)
class Pricing:
    model: str
    input_usd_per_million: float
    output_usd_per_million: float
    known: bool = True
    source: str = "builtin"

    def cost(self, input_tokens: int, output_tokens: int) -> float | None:
        if not self.known:
            return None
        return (
            input_tokens * self.input_usd_per_million / 1_000_000
            + output_tokens * self.output_usd_per_million / 1_000_000
        )


BUILTIN = Pricing(
    model=DEFAULT_MODEL,
    input_usd_per_million=0.15,
    output_usd_per_million=0.60,
    source="内置 gpt-4o-mini 参考价；更换模型必须改 pricing.yaml",
)


def load_pricing(path: str | Path | None = None,
                 model: str | None = None) -> Pricing:
    """读取单价表；未配置的模型返回 known=False，绝不套用别的模型价格。"""
    selected = model or os.getenv("LLM_MODEL") or DEFAULT_MODEL
    source_path = Path(path) if path else DEFAULT_PRICING_PATH
    if not source_path.is_file():
        if path is not None:
            raise FileNotFoundError(f"找不到价格配置文件：{path}")
        return BUILTIN if selected == DEFAULT_MODEL else Pricing(
            selected, 0.0, 0.0, known=False,
            source=f"未配置 {selected} 的单价，cost_usd 不可用",
        )
    payload = yaml.safe_load(source_path.read_text(encoding="utf-8")) or {}
    models = payload.get("models")
    if not isinstance(models, dict):
        raise ValueError("价格配置顶层必须包含 models 映射")
    entry = models.get(selected)
    if not isinstance(entry, dict):
        return Pricing(
            selected, 0.0, 0.0, known=False,
            source=f"价格配置中没有 {selected}，cost_usd 不可用",
        )
    try:
        input_price = float(entry["input_usd_per_million"])
        output_price = float(entry["output_usd_per_million"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(
            f"价格配置 {selected} 缺少合法的 input/output_usd_per_million"
        ) from exc
    return Pricing(
        selected, input_price, output_price,
        source=str(source_path),
    )