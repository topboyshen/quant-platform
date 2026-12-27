"""Paired full-month inference and uniform, equally funded three-stock accounts."""

from __future__ import annotations

import math
import random
from statistics import median, quantiles

from qp.research.full_cost.economics import EXPENSES, amounts, scenario
from qp.research.personal.ledger import INITIAL
from qp.research.personal.report import Row
from qp.research.return_sources.diagnostics import BLOCK, DRAWS, SEED
from qp.research.trend.signals import digest

from . import RANDOM_BOOKS, SEATS
from .account import run
from .signals import Event
from .tape import Tape


def bridge(active: list[Row], matched: list[Row]) -> list[Row]:
    pairs = []
    for x, y in zip(active, matched, strict=True):
        if (
            x["paid"]
            or y["paid"]
            or any(x[k] != y[k] for k in ("through", "month", "complete"))
            or any(r[k] <= 0 for r in (x, y) for k in ("opening", "ending"))
        ):
            raise ValueError("not synchronized positive NAVs")
        pairs.append(
            dict(
                month=x["month"],
                through=x["through"],
                complete=x["complete"],
                active_end=x["ending"],
                reference_end=y["ending"],
                active_factor=x["ending"] / x["opening"],
                reference_factor=y["ending"] / y["opening"],
                increment=round(x["net"] - y["net"], 2),
            )
        )
    return pairs


def resample(pairs: list[Row], size: int) -> list[tuple[float, float, float]]:
    series = [(x["active_factor"], x["reference_factor"]) for x in pairs if x["complete"]]
    if len(series) < size or size <= 0:
        raise ValueError("too few paired months")
    pieces = [series[i : i + size] for i in range(len(series) - size + 1)]
    rng = random.Random(SEED)
    draws = []
    for _ in range(DRAWS):
        path = [pair for part in rng.choices(pieces, k=math.ceil(len(series) / size)) for pair in part][: len(series)]
        active = matched = 1.0
        factor = 0.0
        for a, m in path:
            active *= a
            matched *= m
            factor = factor * m + 1
        draws.append(((active - matched) * INITIAL, factor, matched))
    return draws


def costs(pairs: list[Row], windows: list[Row]) -> tuple[Row, list[Row]]:
    economic = amounts(pairs)
    rows = []
    for size in (BLOCK, 2, 6):
        draws = resample(pairs, size)
        for monthly, upfront in EXPENSES:
            result = scenario(economic, monthly, upfront)
            bounds = quantiles(
                (gross - monthly * factor - upfront * init for gross, factor, init in draws), n=40, method="inclusive"
            )
            wins = sum(r["spread"] > monthly * r["factor"] + upfront * r["initial_factor"] for r in windows)
            rows.append(
                dict(block=size, monthly=monthly, upfront=upfront, **result, low=bounds[0], high=bounds[-1], wins=wins)
            )
    return economic, rows


def randomized(tape: Tape, lo: int, hi: int, events: list[Event], target: float) -> tuple[Row, list[Row]]:
    rng = random.Random(SEED)
    pools = {e.key: e.eligible() for e in events}
    rows = []
    for trial in range(1, RANDOM_BOOKS + 1):
        baskets = {key: tuple(rng.sample(codes, SEATS)) for key, codes in pools.items()}
        stats, _ = run(tape, lo, hi, events, set(), "random", "standard", random=baskets)
        rows.append(
            dict(
                trial=trial,
                picks_sha256=digest(baskets),
                **{
                    k: stats[k]
                    for k in ("profit", "drawdown", "mean_exposure", "costs", "buys", "blocked", "retries", "open_lots")
                },
            )
        )
    values = [x["profit"] for x in rows]
    bounds = quantiles(values, n=40, method="inclusive")
    return dict(
        paths=len(rows),
        low=bounds[0],
        median=median(values),
        high=bounds[-1],
        at_least=sum(x >= target for x in values),
        below=sum(x < target for x in values),
        equal=sum(x == target for x in values),
        target=target,
    ), rows


def verdict(cases: dict[str, Row]) -> Row:
    base = cases["standard"]
    books = base["stats"]
    stop = base["economics"]["spread"] <= 0 or books["A"]["profit"] < 0
    pause = [
        case
        for case in ("standard", "double", "adverse", "late", "partial")
        if cases[case]["stats"]["A"]["drawdown"] > 0.15
        or cases[case]["stats"]["A"]["drawdown"] > cases[case]["stats"]["M"]["drawdown"]
    ]
    return dict(
        status="stop" if stop else "insufficient",
        stop=stop,
        pause=pause,
        not_ahead=[k for k in "MLRF" if books["A"]["profit"] <= books[k]["profit"]],
        lower_positive=base["costs"][0]["low"] > 0,
        concentrated=[k for k, r in base["impact"].items() if r["total"] > 0 and r["remaining"] <= 0],
        promotion_allowed=False,
    )
