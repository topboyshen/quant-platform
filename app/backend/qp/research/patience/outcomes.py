"""Price paths never determine who was admitted or when a ticket was issued."""

from __future__ import annotations

from statistics import fmean

from qp.research.personal.report import Row
from qp.research.rebound import FIRST, SECOND
from qp.research.rebound.outcomes import reveal
from qp.research.return_sources.diagnostics import BLOCK
from qp.research.rotation.diagnostics import bounds, paths

CLOCKS = ("pre", "open", "late", "never", "unknown")
OFFSETS = range(FIRST + 1, 22)


def red(later: Row) -> bool | None:
    values = later["curve"]
    if len(values) != SECOND:
        raise ValueError("need exactly the second prefix")
    return None if None in values else values[-1] < 0


def period(curve: list[float | None], i: int, j: int) -> float | None:
    a, b = curve[i], curve[j]
    return (1 + b) / (1 + a) - 1 if a is not None and b is not None else None


def score(ticket: Row, later: Row, seats: list[Row], dates: list[str | None]) -> Row:
    result = reveal(ticket, seats)
    curve = result["curve"]
    if later["curve"] != curve[:SECOND] or later["prior"] != ticket["seal"] or len(dates) != 21:
        raise ValueError("incompatible evidence")
    clock = "other"
    if ticket["eligible"]:
        repair = result["recover"]
        if repair is None:
            clock = "never" if result["complete"] else "unknown"
        elif repair < SECOND:
            clock = "pre"
        elif repair == SECOND:
            clock = "open"
        else:
            clock = "late"
    return dict(
        ticket, later=later, dates=dates, **result, clock=clock, waiting=period(curve, FIRST, SECOND), red=red(later)
    )


def mean(values: list[float]) -> float | None:
    return fmean(values) if values else None


def eligible(rows: list[Row]) -> tuple[list[Row], list[Row]]:
    pool = [x for x in rows if x["eligible"]]
    return pool, [x for x in pool if x["waiting"] is not None and x["after"] is not None]


def summary(rows: list[Row]) -> Row:
    pool, valid = eligible(rows)
    months = len({x["entry"][:7] for x in valid})
    return dict(
        events=len(rows),
        eligible=len(pool),
        n=len(valid),
        months=months,
        sparse=len(valid) < 10 or months < 4,
        big=sum(x["big"] is True for x in valid),
        wait=mean([x["waiting"] for x in valid]),
        after=mean([x["after"] for x in valid]),
        tail=mean([x["tail"] for x in valid]),
        wait_positive=sum(x["waiting"] > 0 for x in valid),
        after_positive=sum(x["after"] > 0 for x in valid),
    )


def intervals(rows: list[Row], months: list[str]) -> Row:
    _, valid = eligible(rows)
    groups = [[x for x in valid if x["entry"][:7] == m] for m in months]
    totals = [(len(g), sum(x["waiting"] for x in g), sum(x["after"] for x in g)) for g in groups]
    left, right = [], []
    for indices in paths(len(months), BLOCK):
        n = sum(totals[i][0] for i in indices)
        if n:
            left.append(sum(totals[i][1] for i in indices) / n)
            right.append(sum(totals[i][2] for i in indices) / n)
    return dict(wait_interval=bounds(left), after_interval=bounds(right))


def detail(rows: list[Row], months: list[str]) -> Row:
    pool, valid = eligible(rows)
    profile = []
    for offset in OFFSETS:
        i = offset - 1
        recovered = sum(x["recover"] is not None and x["recover"] <= i for x in pool)
        pending = sum(x["observed"] >= i - 10 and (x["recover"] is None or x["recover"] > i) for x in pool)
        known = recovered + pending
        sub = [x for x in valid if x["curve"][i] is not None]
        profile.append(
            dict(
                offset=offset,
                extra=i - FIRST,
                known=known,
                recovered=recovered,
                unrecovered=pending,
                unknown=len(pool) - known,
                wait=mean([v for x in sub if (v := period(x["curve"], FIRST, i)) is not None]),
                remaining=mean([v for x in sub if (v := period(x["curve"], i, 20)) is not None]),
            )
        )
    clocks = []
    for key in CLOCKS:
        stats = summary([x for x in pool if x["clock"] == key])
        clocks.append(dict(clock=key, **{k: stats[k] for k in ("events", "n", "big", "wait", "after", "tail")}))
    return dict(**summary(rows), profile=profile, clocks=clocks, **intervals(rows, months))


def exclusions(rows: list[Row]) -> list[tuple[str, str, set[str]]]:
    masks = []
    for by, field, size in (("exclude_year", "entry", 4), ("exclude_group", "group", None)):
        for label in sorted({r[field][:size] for r in rows}):
            masks.append((by, label, {r["event"] for r in rows if r[field][:size] == label}))
    return masks


def describe(rows: list[Row], months: list[str]) -> tuple[dict[str, Row], list[Row]]:
    tests, checks = {}, []
    for scope, group in (("admitted", [x for x in rows if x["admission"] == "admitted"]), ("all", rows)):
        tests[scope] = detail(group, months)
        for by, value, omit in exclusions(group):
            checks.append(
                dict(scope=scope, by=by, value=value, **summary([r for r in group if r["event"] not in omit]))
            )
    return tests, checks
