"""Common complete cohorts for term comparisons. Censored exits never become zero returns."""

from __future__ import annotations

from collections import defaultdict
from math import fsum
from statistics import fmean, median

from qp.research.leaders import HOLD
from qp.research.leaders.signals import Event
from qp.research.leaders.tape import Tape
from qp.research.personal.report import Row
from qp.research.return_sources.diagnostics import BLOCK
from qp.research.rotation.diagnostics import bounds, paths
from qp.research.rotation.outcomes import future

from . import REVIEWS

STEPS = (*REVIEWS, HOLD)


def returns(ticket: Row, seats: list[Row]) -> Row:
    if [x["code"] for x in seats] != ticket["codes"] or len(seats) != 3:
        raise ValueError("incomplete opening paths")

    def rise(a: int, b: int) -> float | None:
        moves = []
        for seat in seats:
            prices = seat["opens"]
            if prices[a] is None or prices[b] is None:
                return None
            moves.append(prices[b] / prices[a] - 1)
        return fmean(moves)

    return dict(
        segments=[rise(i, i + 1) for i in range(4)],
        cumulative=[rise(0, i + 1) for i in range(4)],
        tail=rise(ticket["confirmed"] // 5, 4) if ticket["confirmed"] else None,
        first_tail=rise(ticket["first"] // 5, 4) if ticket["first"] else None,
    )


def score(tape: Tape, e: Event, last: int, ticket: Row) -> tuple[Row, list[Row]]:
    indices = [e.t + 1 + k for k in (0, *STEPS)]
    seats = []
    for c in ticket["codes"]:
        prices = [q.adjusted_open if i <= last and (q := tape.quote(i, c)) else None for i in indices]
        seats.append(dict(event=e.key, code=c, opens=prices))
    start = ticket["confirmed"]
    sector = future(tape, e.etf, e.t + start + 1, indices[-1], last) if start else None
    return dict(
        ticket,
        dates=[tape.stamp(i) if i <= last else None for i in indices],
        sector_tail=sector,
        **returns(ticket, seats),
    ), seats


def interval(pairs: list[tuple[str, float]], months: list[str]) -> Row:
    monthly: dict[str, list[float]] = defaultdict(list)
    for m, v in pairs:
        monthly[m].append(v)
    counts = [len(monthly[m]) for m in months]
    sums = [fsum(monthly[m]) for m in months]
    draws = [
        fsum(map(sums.__getitem__, idx)) / n
        for idx in paths(len(months), BLOCK)
        if (n := sum(map(counts.__getitem__, idx)))
    ]
    return bounds(draws)


def compare(rows: list[Row], months: list[str] | None = None) -> Row:
    pairs = [(r["entry"][:7], r["tail"]) for r in rows if r["tail"] is not None]
    data = [v for _, v in pairs]
    n = len(data)
    count = len({m for m, _ in pairs})
    result: Row = dict(
        events=len(rows),
        triggered=sum(x["confirmed"] is not None for x in rows),
        n=n,
        wins=sum(v < 0 for v in data),
        mean=fmean(data) if data else None,
        sparse=n < 10 or count < 4,
    )
    if months is None:
        return result
    complete = [x for x in rows if None not in x["segments"]]
    curve = []
    for i, offset in enumerate(STEPS):
        subset = [(r["entry"][:7], r["segments"][i]) for r in complete]
        daily = [v for _, v in subset]
        curve.append(
            dict(
                offset=offset,
                n=len(daily),
                mean=fmean(daily) if daily else None,
                median=median(daily) if daily else None,
                wins=sum(v > 0 for v in daily),
                cumulative=fmean(x["cumulative"][i] for x in complete) if complete else None,
                **interval(subset, months),
            )
        )
    single = [r["first_tail"] for r in rows if r["first_tail"] is not None]
    result.update(
        rises=sum(x > 0 for x in data),
        flat=data.count(0),
        first_rises=sum(x > 0 for x in single),
        first_flat=single.count(0),
        months=count,
        median=median(data) if data else None,
        block=BLOCK,
        first_n=len(single),
        first_mean=fmean(single) if single else None,
        first_wins=sum(v < 0 for v in single),
        curve=curve,
        **interval(pairs, months),
    )
    return result


def describe(rows: list[Row], months: list[str]) -> tuple[dict[str, Row], list[Row]]:
    tests = {}
    checks: list[Row] = []
    for scope in ("admitted", "all"):
        pool = [r for r in rows if scope == "all" or r["admission"] == "admitted"]
        tests[scope] = compare(pool, months)
        subsets: dict[tuple[str, str], list[Row]] = {}
        for flag in (True, False):
            subsets["first", "yes" if flag else "no"] = [r for r in pool if bool(r["first"]) == flag]
        for year in sorted({r["entry"][:4] for r in pool}):
            subsets["exclude_year", year] = [r for r in pool if r["entry"][:4] != year]
        for g in sorted({r["group"] for r in pool}):
            subsets["exclude_group", g] = [r for r in pool if r["group"] != g]
        checks.extend(dict(scope=scope, by=k, value=v, **compare(x)) for (k, v), x in subsets.items())
    return tests, checks
