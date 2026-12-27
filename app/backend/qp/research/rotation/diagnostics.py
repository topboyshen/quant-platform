"""One observation per occurrence. Preserve months with no qualifying sector or no pullback."""

from __future__ import annotations

import math
import random
from collections import defaultdict
from functools import lru_cache
from statistics import fmean, median, quantiles

from qp.research.personal.report import Row
from qp.research.return_sources.diagnostics import BLOCK, DRAWS, SEED

from . import STATES

METRICS = (
    "change",
    "peer_return",
    "sector_return",
    "market_return",
    "sector_excess",
    "peer_excess",
    "relative",
    "ahead",
    "top",
    "bottom",
    "loss",
    "recovered",
    "reached",
    "worst",
    "severe",
)
FLAGS = ("ahead", "top", "bottom", "loss", "recovered", "reached", "severe")


def paths(length: int, size: int) -> tuple[tuple[int, ...], ...]:
    return _paths(length, size, DRAWS, SEED)


@lru_cache(maxsize=8)
def _paths(length: int, size: int, draws: int, seed: int) -> tuple[tuple[int, ...], ...]:
    if length < size or size < 1:
        raise ValueError("insufficient monthly support")
    rng = random.Random(seed)
    return tuple(
        tuple(j for i in rng.choices(range(length - size + 1), k=math.ceil(length / size)) for j in range(i, i + size))[
            :length
        ]
        for _ in range(draws)
    )


def bounds(draws: list[float]) -> Row:
    low = high = None
    if len(draws) >= DRAWS * 0.95:
        q = quantiles(draws, n=40, method="inclusive")
        low, high = q[0], q[-1]
    return dict(draws=DRAWS, defined=len(draws), low=low, high=high)


def event_rows(seats: list[Row]) -> list[Row]:
    groups: dict[str, list[Row]] = defaultdict(list)
    for r in seats:
        groups[r["event"]].append(r)
    events = []
    for key, rows in groups.items():
        first = rows[0]
        record: Row = dict(
            event=key,
            entry=first["entry"],
            group=first["group"],
            regime=first["regime"],
            lag=first["lag"],
            seats=len(rows),
        )
        for k in METRICS:
            vals = [r[k] for r in rows if r[k] is not None]
            record[k] = fmean(vals) if vals else None
            record[k + "_n"] = len(vals)
        events.append(record)
    return events


def summarize(rows: list[Row], months: list[str]) -> Row:
    events = event_rows(rows)
    known = [r for r in events if r["relative"] is not None]
    complete = [r for r in known if r["entry"][:7] in months]
    count = len({r["entry"][:7] for r in known})
    stats: Row = dict(
        seats=len(rows),
        valid=sum(r["relative"] is not None for r in rows),
        events=len(events),
        observed=len(known),
        dates=len({r["entry"] for r in known}),
        months=count,
        sectors=len({r["group"] for r in known}),
        full_months=len({r["entry"][:7] for r in complete}),
        complete=len(complete),
        sparse=len(known) < 10 or count < 4,
        median=median(r["relative"] for r in known) if known else None,
    )
    for k in METRICS:
        xs = [r[k] for r in events if r[k] is not None]
        seats = [r[k] for r in rows if r[k] is not None]
        stats[k] = fmean(xs) if xs else None
        stats[k + "_events"] = len(xs)
        stats[k + "_seats"] = len(seats)
        stats[k + "_pooled"] = fmean(seats) if seats else None
        if k in FLAGS:
            stats[k + "_hits"] = sum(seats)
    return stats


def contrast(events: list[Row]) -> Row:
    groups = [[r["relative"] for r in events if r["regime"] == s and r["relative"] is not None] for s in STATES[:2]]
    a, b = groups
    return dict(continuing=len(a), fading=len(b), gap=fmean(a) - fmean(b) if a and b else None)


def interval(events: list[Row], months: list[str]) -> Row:
    sides = []
    for s in STATES[:2]:
        values: dict[str, list[float]] = defaultdict(list)
        for r in events:
            if r["regime"] == s and r["relative"] is not None:
                values[r["entry"][:7]].append(r["relative"])
        sides.append(([len(values[m]) for m in months], [math.fsum(values[m]) for m in months]))
    (na, sa), (nb, sb) = sides
    draws = []
    for ids in paths(len(months), BLOCK):
        a, b = sum(map(na.__getitem__, ids)), sum(map(nb.__getitem__, ids))
        if a and b:
            draws.append(math.fsum(map(sa.__getitem__, ids)) / a - math.fsum(map(sb.__getitem__, ids)) / b)
    return dict(block=BLOCK, **bounds(draws))


def describe(outcomes: list[Row], months: list[str]) -> tuple[dict[str, Row], list[Row], list[Row], list[Row]]:
    tests = {}
    summaries = []
    robustness = []
    events: list[Row] = []
    for scope in ("admitted", "all"):
        cohort = [r for r in outcomes if scope == "all" or r["admission"] == "admitted"]
        cells: dict[str, Row] = {}
        for draw in (True, False, None, "all"):
            subset = [r for r in cohort if draw == "all" or r["pullback"] is draw]
            if draw != "all":
                events.extend(dict(scope=scope, pullback=draw, **r) for r in event_rows(subset))
            for s in STATES:
                base = [r for r in subset if r["regime"] == s]
                group = summarize(base, months)
                if draw is True:
                    cells[s] = group
                keys = dict(scope=scope, pullback=draw, regime=s)
                summaries.append(dict(**keys, condition="all", flag=None, **group))
                for column in ("lag", "warn"):
                    for flag in (True, False, None):
                        members = [r for r in base if r[column] is flag]
                        if members:
                            summaries.append(dict(**keys, condition=column, flag=flag, **summarize(members, months)))
        target = event_rows([r for r in cohort if r["pullback"] is True])
        for key in ("group", "year"):
            years = [r["entry"][:4] if key == "year" else r["group"] for r in target]
            for item in sorted(set(years)):
                kept = [r for k, r in zip(years, target, strict=True) if k != item]
                robustness.append(dict(scope=scope, dimension=key, omit=item, **contrast(kept)))
        tests[scope] = dict(
            **contrast(target),
            **interval(target, months),
            cells=cells,
            complete=contrast([r for r in target if r["entry"][:7] in months]),
            sparse=any(cells[k]["sparse"] for k in STATES[:2]),
        )
    return tests, summaries, robustness, events
