"""Ex-post attribution is strictly downstream of the at-close plan."""

from __future__ import annotations

from collections import defaultdict
from statistics import fmean, median

from qp.research.personal.report import Row

from . import HORIZONS, SEATS
from .signals import Event
from .tape import Tape


def average(xs: list[float]) -> float | None:
    return fmean(xs) if xs else None


def concentration(returns: dict[str, float], picks: tuple[str, ...]) -> Row:
    ordered = sorted(returns, key=lambda c: (-returns[c], c))
    winners = ordered[:SEATS]
    positive = [max(0.0, returns[c]) for c in ordered]
    mass = sum(positive)
    tenth = (len(ordered) + 9) // 10
    hhi = sum((x / mass) ** 2 for x in positive) if mass > 0 else None
    covered = all(c in returns for c in picks) and bool(picks)
    return dict(
        matched=len(ordered),
        ew=average(list(returns.values())),
        winners=winners,
        excluding_top3=average([returns[c] for c in ordered[SEATS:]]),
        positive=mass,
        negative=sum(min(x, 0.0) for x in returns.values()),
        top1=positive[0] / mass if mass else None,
        top3=sum(positive[:SEATS]) / mass if mass else None,
        top10pct=sum(positive[:tenth]) / mass if mass else None,
        hhi=hhi,
        effective=1 / hhi if hhi else None,
        hits=len(set(winners) & set(picks)) if covered else None,
        expected_hits=len(winners) * len(picks) / len(ordered) if covered else None,
        captured=sum(max(0.0, returns[c]) for c in picks) / mass if covered and mass else None,
        expected_share=len(picks) / len(ordered) if covered and mass else None,
    )


def outcome(tape: Tape, e: Event, hi: int, days: int, admission: str) -> tuple[Row, list[Row]]:
    if days not in HORIZONS:
        raise ValueError("unregistered horizon")
    start = e.t + 1
    end = start + days
    members = e.eligible()
    row: Row = dict(
        event=e.key,
        group=e.group,
        signal=tape.stamp(e.t),
        entry=tape.stamp(start),
        end=tape.stamp(end) if end <= hi else None,
        horizon=days,
        admission=admission,
        eligible=len(members),
        ready=bool(e.picks),
        retained=len(set(e.picks["A"]) & set(e.picks["L"])) if e.picks else None,
    )
    if end > hi:
        return row, []
    rows = []
    changes = {}
    for c in members:
        start_q = tape.quote(start, c)
        end_q = tape.quote(end, c)
        r = end_q.adjusted_open / start_q.adjusted_open - 1 if start_q and end_q else None
        if r is not None:
            changes[c] = r
        rows.append(
            dict(
                event=e.key,
                group=e.group,
                horizon=days,
                code=c,
                open0=start_q.adjusted_open if start_q else None,
                open1=end_q.adjusted_open if end_q else None,
                change=r,
                early_rank=e.members[c]["early_rank"],
                late_rank=e.members[c]["late_rank"],
            )
        )
    row.update(concentration(changes, e.picks.get("A", ())))
    ordered = sorted(changes, key=lambda c: (-changes[c], c))
    ranks = {c: i for i, c in enumerate(ordered, 1)}
    for r0 in rows:
        r0["outcome_rank"] = ranks.get(r0["code"])
    for book in ("A", "M", "L", "R"):
        picks = e.picks.get(book, ())
        row[book] = fmean(changes[c] for c in picks) if picks and all(c in changes for c in picks) else None
    row["edge"] = row["A"] - row["M"] if row["A"] is not None and row["M"] is not None else None
    row["vs_ew"] = row["A"] - row["ew"] if row["A"] is not None and row["ew"] is not None else None
    return row, rows


def describe(rows: list[Row], days: int, admitted: bool) -> Row:
    candidates = [
        x for x in rows if x["horizon"] == days and x["ready"] and (not admitted or x["admission"] == "admitted")
    ]
    valid = [x for x in candidates if x["end"]]
    pairs = [x for x in valid if x["edge"] is not None]
    by_day: dict[str, list[float]] = defaultdict(list)
    for x in pairs:
        by_day[x["signal"]].append(x["edge"])

    def mean(key: str) -> float | None:
        return average([x[key] for x in valid if x[key] is not None])

    def mid(key: str) -> float | None:
        z = [x[key] for x in valid if x[key] is not None]
        return median(z) if z else None

    complete = [x["edge"] for x in pairs if x["matched"] == x["eligible"]]
    return dict(
        horizon=days,
        scope="admitted" if admitted else "all",
        candidates=len(candidates),
        matured=len(valid),
        censored=len(candidates) - len(valid),
        pairs=len(pairs),
        stocks=sum(x["eligible"] for x in valid),
        matched=sum(x["matched"] for x in valid),
        complete_pairs=len(complete),
        complete_edge=average(complete),
        wins=sum(x["edge"] > 0 for x in pairs),
        dates=len(by_day),
        per_day=average([fmean(a) for a in by_day.values()]),
        edge=mean("edge"),
        edge_median=mid("edge"),
        vs_ew=mean("vs_ew"),
        a_paired=average([x["A"] for x in pairs]),
        m_paired=average([x["M"] for x in pairs]),
        available_hits=sum(x["hits"] is not None for x in valid),
        hits=mean("hits"),
        expected_hits=mean("expected_hits"),
        captured=mean("captured"),
        expected_share=mean("expected_share"),
        positive_groups=sum(x["positive"] > 0 for x in valid),
        top1=mid("top1"),
        top3=mid("top3"),
        top10pct=mid("top10pct"),
        hhi=mid("hhi"),
        effective=mid("effective"),
        ew=mean("ew"),
        excluding_top3=mean("excluding_top3"),
        retained=mean("retained"),
    )


def breakdown(holdings: list[Row], a_profit: float, m_profit: float) -> tuple[list[Row], dict[str, Row]]:
    rows = []
    impact = {}
    for dimension in ("code", "group", "event"):
        pnl: dict[str, dict[str, int]] = defaultdict(lambda: {"A": 0, "M": 0})
        for r in holdings:
            if r["book"] in ("A", "M"):
                pnl[r[dimension]][r["book"]] += round(100 * r["net"])
        if any(sum(p[b] for p in pnl.values()) != round(v * 100) for b, v in (("A", a_profit), ("M", m_profit))):
            raise ValueError("unbalanced net attribution")
        count = 2 if dimension == "event" else 1
        for key, entry in sorted(pnl.items()):
            rows.append(
                dict(
                    dimension=dimension,
                    key=key,
                    A=entry["A"] / 100,
                    M=entry["M"] / 100,
                    edge=(entry["A"] - entry["M"]) / 100,
                )
            )
        for measure in ("profit", "edge"):
            amounts = {k: v["A"] - (v["M"] if measure == "edge" else 0) for k, v in pnl.items()}
            ranked = sorted(amounts, key=lambda k: (-amounts[k], k))
            omit = ranked[:count]
            total = sum(amounts.values())
            positive = sum(max(0, x) for x in amounts.values())
            removed = sum(amounts[k] for k in omit)
            impact[dimension + "_" + measure] = dict(
                keys=omit,
                total=total / 100,
                removed=removed / 100,
                remaining=(total - removed) / 100,
                positive=positive / 100,
                positive_share=sum(max(0, amounts[k]) for k in omit) / positive if positive else None,
            )
    return rows, impact
