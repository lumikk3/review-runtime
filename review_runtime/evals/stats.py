"""小样本统计工具：bootstrap 95% 置信区间与配对比较。

样本量在 30 左右时，只报一个均值很容易被单条异常样本带偏。
这里用固定种子的非参数 bootstrap，报告均值的区间，而不是伪造显著性。
"""

from __future__ import annotations

import random
from collections.abc import Iterable


def _percentile(values: list[float], fraction: float) -> float:
    ordered = sorted(values)
    if not ordered:
        raise ValueError("percentile 需要非空样本")
    position = (len(ordered) - 1) * fraction
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    weight = position - lower
    return ordered[lower] * (1 - weight) + ordered[upper] * weight


def bootstrap_mean(values: Iterable[float | None], *, n_boot: int = 2000,
                   seed: int = 7, alpha: float = 0.05) -> dict | None:
    clean = [float(value) for value in values if value is not None]
    if not clean:
        return None
    rng = random.Random(seed)
    means = []
    size = len(clean)
    for _ in range(n_boot):
        sample = [clean[rng.randrange(size)] for _ in range(size)]
        means.append(sum(sample) / size)
    return {
        "n": size,
        "mean": sum(clean) / size,
        "lower": _percentile(means, alpha / 2),
        "upper": _percentile(means, 1 - alpha / 2),
        "n_boot": n_boot,
        "seed": seed,
    }


def paired_bootstrap(differences: Iterable[float | None], *,
                     n_boot: int = 2000, seed: int = 7,
                     alpha: float = 0.05) -> dict | None:
    return bootstrap_mean(
        differences, n_boot=n_boot, seed=seed, alpha=alpha,
    )


def per_case_differences(treated: dict[str, list[float | None]],
                         control: dict[str, list[float | None]],
                         ) -> list[float]:
    """按 case 先求均值再作差，避免同一 case 的重复次数不平衡时失真。"""
    diffs = []
    for case_id in sorted(set(treated) & set(control)):
        left = [value for value in treated[case_id] if value is not None]
        right = [value for value in control[case_id] if value is not None]
        if not left or not right:
            continue
        diffs.append(sum(left) / len(left) - sum(right) / len(right))
    return diffs