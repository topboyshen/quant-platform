"""Keep exit timing, capacity reuse and actual capital at work separately auditable."""

from __future__ import annotations

from qp.research.leaders.signals import Event, Sample
from qp.research.leaders.tape import Tape
from qp.research.persistence.attribution import cents
from qp.research.personal.report import Row
from qp.research.rotation.exposure import legs
from qp.research.rotation.portfolio import Ledger

from . import BOOKS, GRID_CASES, SIMPLE
from .outcomes import OFFSETS, exclusions
from .portfolio import Log, run


def efficiency(values: list[Row]) -> Row:
    amount = sum(cents(x["prior"]) + cents(x["post"]) for x in values) / 200
    profit = sum(cents(x["net"]) for x in values) / 100
    return dict(capital_days=amount, efficiency=profit * 10000 / amount if amount else None)


def attribute(
    events: list[Event], logs: dict[str, Ledger], stats: dict[str, Row], dates: list[str], lo: int
) -> list[Row]:
    current, base = logs["R"], logs["W"]
    if not isinstance(current, Log) or not isinstance(base, Log):
        raise ValueError("missing allocation logs")
    rows: list[Row] = []
    for e in events:
        sums = {k: sum(cents(x["net"]) for x in log.holdings if x["event"] == e.key) for k, log in logs.items()}
        held = [x for x in current.holdings if x["event"] == e.key]
        due = e.t + 21 - lo
        rows.append(
            dict(
                event=e.key,
                group=e.group,
                **{k: sums[k] / 100 for k in BOOKS},
                total=(sums["R"] - sums["K"]) / 100,
                exit=(sums["L"] - sums["K"]) / 100,
                wait=(sums["W"] - sums["L"]) / 100,
                reuse=(sums["R"] - sums["W"]) / 100,
                original=e.key in base.admitted,
                selected=e.key in current.admitted,
                buys=len(held),
                exits=sum(x["closed"] and dates.index(x["through"]) < due for x in held),
                released=current.released.get(e.key),
                slot_days=current.saved.get(e.key, 0),
            )
        )
    if any(sum(cents(x[k]) for x in rows) != cents(stats[k]["profit"]) for k in BOOKS):
        raise ValueError("missing event profit")
    return rows


def capacity(rows: list[Row]) -> Row:
    new = [x for x in rows if x["selected"] and not x["original"]]
    lost = [x for x in rows if not x["selected"] and x["original"]]
    common = [x for x in rows if x["selected"] and x["original"]]
    pairs = dict(
        late=("W", "K"),
        timing=("R", "X"),
        early_reuse=("X", "L"),
        universal=("V", "U"),
        red=("S", "W"),
        acceleration=("A", "W"),
    )
    return dict(
        added=len(new),
        filled=sum(x["buys"] > 0 for x in new),
        lost=len(lost),
        freed=sum(x["released"] is not None for x in rows),
        slot_days=sum(x["slot_days"] for x in rows),
        new_net=sum(cents(x["R"]) for x in new) / 100,
        displaced=-sum(cents(x["W"]) for x in lost) / 100,
        common=sum(cents(x["reuse"]) for x in common) / 100,
        **{k: sum(cents(x[k]) for x in rows) / 100 for k in ("exit", "wait", "reuse", "total")},
        **{k: sum(cents(x[a]) - cents(x[b]) for x in rows) / 100 for k, (a, b) in pairs.items()},
    )


def verdict(z: Row, test: Row, control: Row) -> Row:
    stats = z["stats"]
    spread = z["economics"]["spread"]
    matched = z["equal"]["K"]["matched"]
    profit = stats["R"]["profit"]
    stop = min(profit, spread, matched) <= 0
    return dict(
        status="stop" if stop else "insufficient",
        promotion_allowed=False,
        stop=stop,
        **{k: z["capacity"][k] for k in ("exit", "wait", "late", "reuse")},
        direction=spread,
        matched=matched,
        profit=profit,
        sparse=test["sparse"],
        above_random=profit > control["median"],
        above_simple=all(profit > stats[k]["profit"] for k in SIMPLE),
        drawdown_flag=stats["R"]["drawdown"] > min(stats["K"]["drawdown"], 0.15),
    )


def timing(tape: Tape, band: Sample, tickets: dict[str, Row], cases: dict[str, Row]) -> list[Row]:
    rows = []
    for case in GRID_CASES:
        base = cents(cases[case]["stats"]["K"]["profit"])
        for book in ("W", "R"):
            prev = None
            for extra, offset in enumerate(OFFSETS):
                stats, log = run(
                    tape, band.start, band.end, band.events, set(), tickets, book, case, extra=extra, trace=True
                )
                profit = cents(stats["profit"])
                rows.append(
                    dict(
                        case=case,
                        extra=extra,
                        offset=offset,
                        reuse=book == "R",
                        **{
                            k: stats[k]
                            for k in (
                                "profit",
                                "costs",
                                "drawdown",
                                "mean_exposure",
                                "buys",
                                "blocked",
                                "retries",
                                "open_lots",
                            )
                        },
                        admitted=len(log.admitted),
                        freed=len(log.released),
                        slot_days=sum(log.saved.values()),
                        **efficiency(legs(log)),
                        spread=(profit - base) / 100,
                        increment=None if prev is None else (profit - prev) / 100,
                    )
                )
                prev = profit
    return rows


def influence(tape: Tape, band: Sample, tickets: dict[str, Row], z: Row, rows: list[Row]) -> list[Row]:
    changes = []
    selected = {x["event"]: cents(x["R"]) for x in z["attribution"] if x["selected"]}
    for x in rows:
        key = x["event"]
        if key not in selected or not x["eligible"] or x["dates"][16] is None:
            continue
        stats, log = run(tape, band.start, band.end, band.events, set(), tickets, "R", "standard", trace=True, omit=key)
        direct = sum(cents(h["net"]) for h in log.holdings if h["event"] == key) - selected[key]
        net = cents(stats["profit"]) - cents(z["stats"]["R"]["profit"])
        changes.append(
            dict(
                event=key,
                profit=stats["profit"],
                difference=net / 100,
                direct=direct / 100,
                downstream=(net - direct) / 100,
                versus=(cents(stats["profit"]) - cents(z["stats"]["K"]["profit"])) / 100,
            )
        )
    return changes


def omissions(tape: Tape, band: Sample, tickets: dict[str, Row], rows: list[Row]) -> list[Row]:
    results = []
    for by, label, drop in exclusions(rows):
        selected = [e for e in band.events if e.key not in drop]
        net = {
            book: run(tape, band.start, band.end, selected, set(), tickets, book, "standard")[0]["profit"]
            for book in ("R", "K", "W")
        }
        results.append(
            dict(
                by=by,
                value=label,
                **net,
                spread=(cents(net["R"]) - cents(net["K"])) / 100,
                reuse=(cents(net["R"]) - cents(net["W"])) / 100,
            )
        )
    return results
