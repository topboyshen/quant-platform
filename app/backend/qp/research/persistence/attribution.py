"""All planned seats reconcile in fen, including failed entries, missed gains and budget effects."""

from __future__ import annotations

from collections import defaultdict

from qp.research.leaders.account import Journal
from qp.research.leaders.signals import Event
from qp.research.personal.report import Row

from .diagnostics import flag


def cents(x: float) -> int:
    return round(x * 100)


def ledger_rows(events: list[Event], labels: list[Row], logs: dict[str, Journal]) -> list[Row]:
    realized = {
        (book, r["event"], r["code"]): r
        for book, journal in logs.items()
        for r in journal.holdings
        if book in ("P", "A", "D")
    }
    failed = {
        (book, r["event"], r["code"]): r["reason"]
        for book, journal in logs.items()
        for r in journal.issues
        if r["kind"] in ("buy", "filter", "clock")
    }
    terminal = {(x["event"], x["code"]): x for x in labels if x["offset"] == 0 and x["horizon"] == 20}
    review = {(x["event"], x["code"]): x for x in labels if x["offset"] > 0}
    rows = []
    for e in events:
        for c in e.picks["A"]:
            label = terminal[e.key, c]
            after = review.get((e.key, c))
            skip = label["warn"] is not False
            tail = (
                "missing"
                if label["rank"] is None
                else "high"
                if label["top"]
                else "low"
                if label["bottom"]
                else "middle"
            )
            r: Row = dict(
                event=e.key,
                group=e.group,
                slot=label["slot"],
                code=c,
                name=e.members[c]["name"],
                score=label["score"],
                skipped=skip,
                review_score=after["score"] if after else None,
                tail=tail,
            )
            pnl = {}
            for book in ("P", "A", "D"):
                key = (book, e.key, c)
                lot = realized.get(key)
                pnl[book] = cents(lot["net"]) if lot else 0
                r[book] = pnl[book] / 100
                r[book + "_reason"] = failed.get(key, "filled" if lot else "not_ordered")
                r[book + "_entry"] = lot["entry"] if lot else None
                r[book + "_through"] = lot["through"] if lot else None
            if skip and (r["P_reason"] != "held_cash" or pnl["P"]):
                raise ValueError("filtered seat was filled")
            delta = pnl["P"] - pnl["A"]
            r.update(
                edge=delta / 100,
                avoided=max(0, -pnl["A"]) / 100 if skip else 0.0,
                forgone=max(0, pnl["A"]) / 100 if skip else 0.0,
                resize=0.0 if skip else delta / 100,
                review_edge=(pnl["D"] - pnl["A"]) / 100,
            )
            rows.append(r)
    return rows


def reconcile(rows: list[Row], stats: dict[str, Row]) -> tuple[list[Row], Row, Row]:
    totals = {
        k: sum(cents(x[k]) for x in rows)
        for k in ("P", "A", "D", "edge", "avoided", "forgone", "resize", "review_edge")
    }
    if (
        any(totals[b] != cents(stats[b]["profit"]) for b in ("P", "A", "D"))
        or totals["edge"] != totals["P"] - totals["A"]
        or totals["review_edge"] != totals["D"] - totals["A"]
        or totals["avoided"] - totals["forgone"] + totals["resize"] != totals["edge"]
    ):
        raise ValueError("unreconciled seat attribution")
    split = []
    impact = {}
    for dimension in ("event", "group", "code", "tail"):
        by: dict[str, list[Row]] = defaultdict(list)
        for x in rows:
            by[x[dimension]].append(x)
        values = {}
        for key, group in sorted(by.items()):
            sums = {k: sum(cents(x[k]) for x in group) for k in totals}
            values[key] = sums["edge"]
            split.append(
                dict(
                    dimension=dimension,
                    key=key,
                    seats=len(group),
                    skipped=sum(x["skipped"] for x in group),
                    **{k: v / 100 for k, v in sums.items()},
                )
            )
        if dimension == "tail":
            continue
        keys = sorted(by, key=lambda k: (-values[k], k))[: 2 if dimension == "event" else 1]
        positive = sum(max(0, v) for v in values.values())
        removed = sum(values[k] for k in keys)
        impact[dimension] = dict(
            keys=keys,
            total=totals["edge"] / 100,
            positive=positive / 100,
            removed=removed / 100,
            remaining=(totals["edge"] - removed) / 100,
            net_share=removed / totals["edge"] if totals["edge"] > 0 else None,
            positive_share=sum(max(0, values[k]) for k in keys) / positive if positive else None,
        )
    summary = {k: v / 100 for k, v in totals.items()}
    summary.update(
        planned=len(rows),
        skipped=sum(r["skipped"] for r in rows),
        winners=sum(r["forgone"] > 0 for r in rows),
        losers=sum(r["avoided"] > 0 for r in rows),
        unfilled=sum(r["skipped"] and r["A_reason"] != "filled" for r in rows),
    )
    return split, impact, summary


def verdict(cases: dict[str, Row], diagnostic: Row, control: Row) -> Row:
    base = cases["standard"]
    books = base["stats"]
    delta = base["economics"]["spread"]
    stop = delta <= 0 or books["P"]["profit"] < 0
    return dict(
        status="stop" if stop else "insufficient",
        stop=stop,
        identification=flag(diagnostic),
        positive_lower=base["costs"][0]["low"] > 0,
        pause=[
            k
            for k, s in cases.items()
            if s["stats"]["P"]["drawdown"] > 0.15 or s["stats"]["P"]["drawdown"] > s["stats"]["A"]["drawdown"]
        ],
        not_ahead=[k for k in ("A", "S", "X", "D", "E", "M", "F") if books["P"]["profit"] <= books[k]["profit"]],
        above_random=books["P"]["profit"] > control["median"],
        fragile=[k for k in ("event", "group", "code") if delta > 0 and base["impact"][k]["remaining"] <= 0],
        incomplete=bool(
            diagnostic["missing"]
            or diagnostic["unknown"]
            or books["P"]["open_lots"]
            or books["P"]["issues"].get("stale_close")
        ),
        forward_samples=0,
        promotion_allowed=False,
    )
