"""官方赔率归一化和未训练进球模型的赔率回退。"""

from __future__ import annotations

import math


def implied_probabilities(odds: dict[str, float]) -> dict[str, float]:
    """计算原始隐含概率 b_i = 1/o_i"""
    return {k: 1.0 / v for k, v in odds.items() if v and v > 0}


def normalize_probabilities(odds: dict[str, float]) -> dict[str, float]:
    """比例法去水：简单地将各选项隐含概率按比例归一化到 sum=1。

    优点：最简单，始终有解析解
    缺点：假设庄家在各选项上加的 spread 比例相同（通常不成立）
    """
    raw = implied_probabilities(odds)
    s = sum(raw.values())
    if s <= 0:
        raise ValueError("赔率无效，无法归一化")
    return {k: v / s for k, v in raw.items()}


def overround(odds: dict[str, float]) -> float:
    """计算 overround（庄家 margin）= sum(1/o_i) - 1"""
    return sum(1.0 / v for v in odds.values() if v and v > 0) - 1.0


def shin_method(odds: dict[str, float]) -> dict[str, float]:
    """保留历史回退算法，在可解区间内二分查找概率和为 1 的参数。"""
    if not 2 <= len(odds) <= 5:
        raise ValueError("Shin 方法支持 2 至 5 个选项")
    implied = [1.0 / price for price in odds.values()]
    total = sum(implied)
    if total <= 0:
        raise ValueError("赔率无效")

    def weights(z: float) -> list[float]:
        return [
            max(0.0, (math.sqrt(z * z + 4.0 * (1.0 - z) * b * b) - z) / (2.0 * (1.0 - z)))
            for b in implied
        ]

    lo, hi = 0.0, 0.999
    values = implied
    if total - 1.0 >= 1e-6 and sum(weights(hi)) < 1.0:
        while hi - lo >= 1e-10:
            mid = (lo + hi) / 2
            values = weights(mid)
            error = sum(values) - 1.0
            if abs(error) < 1e-10:
                break
            if error > 0:
                lo = mid
            else:
                hi = mid
        else:
            values = weights((lo + hi) / 2)
    scale = sum(values)
    return {k: v / scale for k, v in zip(odds, values, strict=True)}


def fallback_probabilities(odds: dict[str, float]) -> dict[str, float]:
    """沿用原有 1.15 次幂修正，仅用于缺少训练参数的胜平负进球率估计。"""

    def normalized(values: list[float]) -> list[float]:
        total = sum(values)
        return [v / total for v in values]

    shin = normalized([p**1.15 for p in shin_method(odds).values()])
    market = normalized([price**-1.15 for price in odds.values()])
    blend = normalized([(a + b) / 2 for a, b in zip(shin, market, strict=True)])
    return dict(zip(odds, blend, strict=True))
