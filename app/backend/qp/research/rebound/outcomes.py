"""Score frozen screens, including misses, censored clocks and the untradeable offset."""

from __future__ import annotations

from collections import defaultdict
from math import comb, fsum
from statistics import fmean, median

from qp.research.personal.report import Row
from qp.research.return_sources.diagnostics import BLOCK
from qp.research.rotation.diagnostics import bounds, paths

from . import FIRST, SECOND
from .signals import path, scan


def reveal(ticket: Row, seats: list[Row]) -> Row:
    if [x["code"] for x in seats] != ticket["codes"]:
        raise ValueError("changed trio")
    curve = path(seats, 21)
    if curve[:FIRST] != ticket["prefix"]:
        raise ValueError("unlinked opening history")
    end = curve[20]

    def remaining(i: int) -> float | None:
        start = curve[i]
        return (1 + end) / (1 + start) - 1 if end is not None and start is not None else None

    a, b = curve[10:12]
    return dict(
        curve=curve,
        complete=None not in curve,
        whole=end,
        big=None if end is None else round(end, 14) >= 0.1,
        bridge=None if a is None or b is None else b - a,
        tail=remaining(FIRST),
        after=remaining(SECOND),
        **scan(curve),
    )


def ratio(n: int, d: int) -> float | None:
    return n / d if d else None


def gap(a: float | None, b: float | None) -> float | None:
    return a - b if a is not None and b is not None else None


def mean(rows: list[Row], key: str) -> float | None:
    values = [x[key] for x in rows if x[key] is not None]
    return fmean(values) if values else None


def rates(rows: list[Row]) -> Row:
    valid = [x for x in rows if x["big"] is not None]
    tails = [x["tail"] for x in rows if x["tail"] is not None]
    large = [x for x in valid if x["big"]]
    return dict(
        events=len(rows),
        n=len(valid),
        big=len(large),
        rate=ratio(len(large), len(valid)),
        tails=len(tails),
        tail=mean(rows, "tail"),
        median=median(tails) if tails else None,
        positive=sum(v > 0 for v in tails),
        bridge=mean(rows, "bridge"),
        after=mean(rows, "after"),
        complete=sum(x["complete"] for x in rows),
        recovered=sum(x["recover"] is not None for x in rows),
        recovered_n=sum(x["recover"] is not None or x["complete"] for x in rows),
        burst=sum(x["burst"] is not None for x in rows),
        burst_n=sum(x["burst"] is not None or x["complete"] for x in rows),
        reached=sum(x["reach"] is not None for x in rows),
        reached_n=sum(x["reach"] is not None or x["complete"] for x in rows),
        before=sum(x["burst"] is not None and x["reach"] is not None and x["burst"] < x["reach"] for x in large),
        before_entry=sum(x["later"]["active"] is True and x["reach"] is not None and x["reach"] > 16 for x in large),
    )


def probability(n: int, big: int, picks: int, hits: int) -> float | None:
    if not 0 <= hits <= min(big, picks) <= max(big, picks) <= n or n - big < picks - hits:
        raise ValueError("impossible classification")
    if not big or not picks or n == picks or big == n:
        return None
    return sum(comb(big, k) * comb(n - big, picks - k) for k in range(hits, min(big, picks) + 1)) / comb(n, picks)


def difference(rows: list[Row], field: str, months: list[str]) -> Row:
    samples: dict[tuple[bool, str], list[float]] = defaultdict(list)
    for x in rows:
        if x[field] is not None:
            samples[x["state"] == "coil", x["entry"][:7]].append(float(x[field]))
    counts = [[len(samples[b, m]) for m in months] for b in [True, False]]
    totals = [[fsum(samples[b, m]) for m in months] for b in [True, False]]
    draws = []
    for idx in paths(len(months), BLOCK):
        n = sum(map(counts[0].__getitem__, idx))
        m = sum(map(counts[1].__getitem__, idx))
        if n and m:
            draws.append(fsum(map(totals[0].__getitem__, idx)) / n - fsum(map(totals[1].__getitem__, idx)) / m)
    return dict(coil=sum(counts[0]), weak=sum(counts[1]), **bounds(draws))


def compare(rows: list[Row], months: list[str] | None = None) -> Row:
    scoring = [x for x in rows if x["eligible"]]
    known = [x for x in scoring if x["big"] is not None]
    chosen = [x for x in known if x["state"] == "coil"]
    rejected = [x for x in known if x["state"] == "weak"]
    month_count = len({x["entry"][:7] for x in known})
    hits = sum(x["big"] for x in chosen)
    misses = sum(x["big"] for x in rejected)
    total = hits + misses
    precision = ratio(hits, len(chosen))
    miss_rate = ratio(misses, len(rejected))
    result: Row = dict(
        events=len(rows),
        eligible=len(scoring),
        n=len(known),
        months=month_count,
        big=total,
        kept=len(chosen),
        hit=hits,
        miss=misses,
        false_keep=len(chosen) - hits,
        correct_exit=len(rejected) - misses,
        base=ratio(total, len(known)),
        precision=precision,
        recall=ratio(hits, total),
        exit_rate=miss_rate,
        lift=gap(precision, miss_rate),
        edge=gap(mean(chosen, "tail"), mean(rejected, "tail")),
        sparse=min(len(chosen), len(rejected)) < 10 or total < 5 or month_count < 4,
    )
    if months is None:
        return result
    groups = {k: rates([x for x in rows if x["state"] == k]) for k in ("coil", "weak", "clear", "unknown")}
    scores = [rates([x for x in scoring if x["votes"] == v]) for v in range(4)]
    stages = {
        k: rates([x for x in scoring if x["later"]["active"] is v])
        for k, v in (("fast", True), ("slow", False), ("incomplete", None))
    }
    profile = []
    for day in range(11, 21):
        for state in ("coil", "weak"):
            subset = [x for x in scoring if x["state"] == state]
            seen = [x for x in subset if x["observed"] >= day - 10]
            profile.append(
                dict(
                    day=day,
                    state=state,
                    n=len(seen),
                    mean=fmean(x["curve"][day] for x in seen) if seen else None,
                    **{
                        col: sum(x[col] is not None and x[col] <= day for x in seen)
                        for col in ("recover", "burst", "reach")
                    },
                )
            )
    result.update(
        groups=groups,
        scores=scores,
        stages=stages,
        profile=profile,
        losing=sum(x["losing"] is True for x in rows),
        unrated=sum(x["losing"] is True and not x["eligible"] for x in rows),
        ten_unknown=sum(x["losing"] is None for x in rows),
        prior_complete=sum(x["complete"] and x["losing"] is True for x in rows),
        prior_big=sum(x["complete"] and x["losing"] is True and x["big"] is True for x in rows),
        probability=probability(len(known), total, len(chosen), hits),
        rate_interval=difference(known, "big", months),
        tail_interval=difference(known, "tail", months),
    )
    return result


def describe(rows: list[Row], months: list[str]) -> tuple[dict[str, Row], list[Row]]:
    tests = {}
    checks = []
    for scope in ("admitted", "all"):
        pool = [x for x in rows if scope == "all" or x["admission"] == "admitted"]
        tests[scope] = compare(pool, months)
        for by in ("year", "group"):
            keys = [x["entry"][:4] if by == "year" else x["group"] for x in pool]
            for v in sorted(set(keys)):
                left = [x for x, k in zip(pool, keys, strict=True) if k != v]
                checks.append(dict(scope=scope, by="exclude_" + by, value=v, **compare(left)))
    return tests, checks
