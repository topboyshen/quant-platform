"""Score changed seats jointly and distinguish winner frequency from group size."""

from __future__ import annotations

from collections import defaultdict
from math import fsum
from statistics import fmean, median

from qp.research.leaders import HOLD
from qp.research.leaders.signals import Event
from qp.research.leaders.tape import Tape
from qp.research.persistence import REVIEW
from qp.research.personal.report import Row
from qp.research.restart import CHECK
from qp.research.return_sources.diagnostics import BLOCK
from qp.research.rotation.diagnostics import bounds, paths
from qp.research.rotation.outcomes import future
from qp.research.trend.signals import BENCH

from . import ROLES


def paired(seats: dict[str, Row], pairs: list[Row], field: str) -> float | None:
    gaps = []
    for p in pairs:
        old, new = seats[p["out"]][field], seats[p["into"]][field]
        if old is None or new is None:
            return None
        gaps.append(new - old)
    return fmean(gaps) if gaps else None


def by_role(seats: list[Row], field: str, needed: int, ready: bool) -> Row | None:
    pool = [x for x in seats if x["valid"] and x[field] is not None]
    if not ready or len(pool) < needed or {x["role"] for x in pool} != set(ROLES):
        return None
    winner = min(pool, key=lambda x: (-x[field], x["code"]))
    avg = fmean(x[field] for x in pool)
    groups = {}
    for key in ROLES:
        returns = [x[field] for x in pool if x["role"] == key]
        groups[key] = dict(
            n=len(returns), base=len(returns) / len(pool), mean=fmean(returns), relative=fmean(returns) - avg
        )
    return dict(winner=winner["code"], leader=winner["role"], runner=avg, groups=groups)


def measures(r: Row) -> Row:
    seats = {s["code"]: s for s in r["seats"]}
    result = by_role(r["seats"], "whole", r["needed"], r["ready"])
    return dict(
        gap=paired(seats, r["pairs"], "whole"),
        short=paired(seats, r["pairs"], "change"),
        winner=result["winner"] if result else None,
        runner=result["runner"] if result else None,
    )


def score(tape: Tape, e: Event, last: int, ticket: Row) -> Row:
    lo, mid, end = e.t + REVIEW + 1, e.t + CHECK + 1, e.t + HOLD + 1

    def outcome(c: str, i: int) -> float | None:
        if i > last:
            return None
        a, b = tape.quote(lo, c), tape.quote(i, c)
        return b.adjusted_open / a.adjusted_open - 1 if a and b else None

    seats = [dict(s, change=outcome(s["code"], mid), whole=outcome(s["code"], end)) for s in ticket["seats"]]
    r = dict(
        ticket,
        seats=seats,
        start=tape.stamp(lo) if lo <= last else None,
        late=tape.stamp(mid) if mid <= last else None,
        end=tape.stamp(end) if end <= last else None,
        sector=future(tape, e.etf, lo, end, last),
        market=future(tape, BENCH, lo, end, last),
    )
    r.update(measures(r))
    return r


def role_stats(rows: list[Row]) -> Row:
    def evaluated(field: str) -> list[Row]:
        return [v for x in rows if (v := by_role(x["seats"], field, x["needed"], x["ready"])) is not None]

    full, short = evaluated("whole"), evaluated("change")
    stats: Row = dict(winners=len(full), roles=[])
    for key in ROLES:
        group = [x["groups"][key] for x in full]
        first = [x["groups"][key] for x in short]
        wins = sum(r["leader"] == key for r in full)
        stats[key + "_share"] = wins / len(full) if full else None
        stats["roles"].append(
            dict(
                role=key,
                n=len(full),
                short_n=len(first),
                winners=wins,
                count=sum(r["n"] for r in group),
                base=fmean(x["base"] for x in group) if group else None,
                mean=fmean(x["mean"] for x in group) if group else None,
                relative=fmean(x["relative"] for x in group) if group else None,
                positive=sum(x["mean"] > 0 for x in group),
                short=fmean(x["mean"] for x in first) if first else None,
                short_relative=fmean(x["relative"] for x in first) if first else None,
            )
        )
    return stats


def compare(rows: list[Row], months: list[str] | None = None) -> Row:
    data = [x["gap"] for x in rows if x["gap"] is not None]
    early = [x["short"] for x in rows if x["short"] is not None]
    monthly: dict[str, list[float]] = defaultdict(list)
    for r in rows:
        if r["gap"] is not None:
            monthly[r["entry"][:7]].append(r["gap"])
    n = len(data)
    wins = sum(x > 0 for x in data)
    result: Row = dict(
        events=len(rows),
        triggered=sum(x["trigger"] for x in rows),
        pairs=sum(len(x["pairs"]) for x in rows),
        n=n,
        wins=wins,
        gap=fmean(data) if data else None,
        short=fmean(early) if early else None,
        sparse=n < 10 or len(monthly) < 4,
    )
    if months is not None:
        counts = [len(monthly[m]) for m in months]
        sums = [fsum(monthly[m]) for m in months]
        draws = [
            fsum(map(sums.__getitem__, ids)) / k
            for ids in paths(len(months), BLOCK)
            if (k := sum(map(counts.__getitem__, ids)))
        ]
        result.update(
            months=sum(bool(v) for v in monthly.values()),
            ready=sum(x["ready"] for x in rows),
            short_n=len(early),
            win_rate=wins / n if n else None,
            median=median(data) if data else None,
            block=BLOCK,
            **bounds(draws),
            **role_stats(rows),
        )
    return result


def describe(rows: list[Row], months: list[str]) -> tuple[dict[str, Row], list[Row]]:
    tests = {}
    checks: list[Row] = []
    for scope in ("admitted", "all"):
        pool = [r for r in rows if scope == "all" or r["admission"] == "admitted"]
        tests[scope] = compare(pool, months)
        subsets: dict[tuple[str, str], list[Row]] = {}
        for state in ("continue", "split", "fade", "unknown"):
            subsets["regime", state] = [r for r in pool if r["regime"] == state]
        for flag in (True, False):
            subsets["candidate", "yes" if flag else "no"] = [r for r in pool if r["candidate"] is flag]
        for year in sorted({r["entry"][:4] for r in pool}):
            subsets["exclude_year", year] = [r for r in pool if r["entry"][:4] != year]
        for g in sorted({r["group"] for r in pool}):
            subsets["exclude_group", g] = [r for r in pool if r["group"] != g]
        checks.extend(dict(scope=scope, by=k, value=v, **compare(x)) for (k, v), x in subsets.items())
    return tests, checks
