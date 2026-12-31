"""Shared 65-day sector comparison for the dashboard and the simulated account."""

from __future__ import annotations

import itertools
import math
from typing import Any

from qp.research.industry import GROUPS
from qp.research.trend.signals import BENCH

NAMES = dict(GROUPS.values())
Row = dict[str, Any]


def indicators(prices: list[float]) -> tuple[float, float]:
    return prices[-1] / prices[-61] - 1, prices[-1] / (math.fsum(prices[-60:]) / 60) - 1


def compare(prices: dict[str, list[float]]) -> Row | None:
    """Five trailing 60-session comparisons. Never rank a partial panel."""
    if prices.keys() != {BENCH, *NAMES}:
        return None
    for values in prices.values():
        if len(values) != 65 or not all(math.isfinite(x) and x > 0 for x in values):
            return None
        # A raw ETF split must not become an apparent leader or a market crash.
        if any(not 0.75 <= b / a <= 1.40 for a, b in itertools.pairwise(values)):
            return None
    bench = [indicators(prices[BENCH][:end]) for end in range(61, 66)]
    sectors: list[Row] = []
    for code, name in NAMES.items():
        series = [indicators(prices[code][:end]) for end in range(61, 66)]
        leads = [gap > 0 and ret > base[0] for (ret, gap), base in zip(series, bench, strict=True)]
        ret, gap = series[-1]
        sectors.append(
            {
                "code": code,
                "name": name,
                "ret": ret,
                "gap": gap,
                "days": sum(leads),
                "strong": leads[-1] and sum(leads) >= 3,
            }
        )
    sectors.sort(key=lambda r: (-r["ret"], r["code"]))
    return {"ret": bench[-1][0], "gap": bench[-1][1], "sectors": sectors}
