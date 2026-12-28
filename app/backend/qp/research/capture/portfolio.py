"""Decide after the close, sell no earlier than the next auction and keep original reservations."""

from __future__ import annotations

import random
from collections import defaultdict
from statistics import median, quantiles

from qp.research.leaders.signals import Event
from qp.research.leaders.tape import Tape
from qp.research.personal.report import Row
from qp.research.restart.portfolio import FixedExpiry
from qp.research.return_sources.diagnostics import SEED
from qp.research.rotation.portfolio import Ledger
from qp.research.trend.signals import digest

from . import BOOKS, CASES, RANDOM_PATHS


def eligible(events: list[Event], tickets: dict[str, Row], hi: int) -> dict[str, tuple[str, ...]]:
    return {
        e.key: e.picks["A"] for e in events if tickets[e.key]["ready"] and e.t + tickets[e.key]["confirmed"] + 1 <= hi
    }


def run(
    tape: Tape,
    lo: int,
    hi: int,
    events: list[Event],
    ends: set[int],
    tickets: dict[str, Row],
    book: str,
    case: str,
    *,
    draw: bool = False,
    trace: bool = False,
    null: dict[str, str] | None = None,
    skip: frozenset[str] = frozenset(),
) -> tuple[Row, Ledger]:
    if lo < 1 or lo > hi or book not in BOOKS or case not in CASES or len({e.key for e in events}) != len(events):
        raise ValueError("invalid clock or comparison")
    if null is not None:
        pool = eligible(events, tickets, hi)
        if (
            book != "C"
            or case != "standard"
            or draw
            or set(null) != set(pool)
            or any(c not in pool[k] for k, c in null.items())
        ):
            raise ValueError("invalid random seat")
    if skip and (
        draw or case != "standard" or book not in ("C", "K") or null is not None or not skip <= {e.key for e in events}
    ):
        raise ValueError("invalid omission")
    acc = FixedExpiry(tape, "A", case, draw, trace)
    acc.adverse = case == "adverse" and book == "C"
    lag = int(case == "lag_all")
    delay = lag + int(case == "delay" and book == "C")
    entries: dict[int, list[Event]] = defaultdict(list)
    observations: dict[int, list[tuple[Event, Row]]] = defaultdict(list)
    for e in events:
        x = tickets[e.key]
        if (
            not lo <= e.t + 1 <= hi
            or x["origin"] != e.seal
            or x["signal"] != tape.stamp(e.t)
            or tuple(x["codes"]) != e.picks["A"]
            or any(r["asof"] != tape.stamp(e.t + r["offset"]) for r in x["reviews"])
        ):
            raise ValueError("changed roster or clock")
        if e.key in skip:
            continue
        entries[e.t + 1 + lag].append(e)
        if book in ("T", "Q"):
            acc.due[e.t + 1 + delay + (10 if book == "T" else 15)].append((e.key, e.picks["A"]))
        elif book != "K":
            for r in x["reviews"]:
                observations[e.t + r["offset"]].append((e, r))
    seen = set()
    for i in range(lo, hi + 1):
        acc.advance(i, entries.get(i, []), i in ends or i == hi, i in ends, None)
        for e, r in observations.get(i, []):
            trigger = r["regime"] == "fade" if book == "S" else r["trigger"]
            if not trigger or e.key in seen:
                continue
            seen.add(e.key)
            ticket = tickets[e.key]
            if r["offset"] != ticket["first" if book == "S" else "confirmed"]:
                raise ValueError("premature retention")
            keep = ticket["keep"].get(book, [])
            if null is not None and e.key in null:
                keep = [null[e.key]]
            acc.due[i + 1 + delay].append((e.key, tuple(c for c in e.picks["A"] if c not in keep)))
    return acc.summary(), acc.journal


def impact(tape: Tape, lo: int, hi: int, events: list[Event], tickets: dict[str, Row], focus: Row) -> Row:
    result = {}
    for book in ("C", "K"):
        rows = []
        totals = focus[book]["events"]
        for count in (1, 3, 5):
            excluded = [x["key"] for x in totals["leaders"][:count]]
            state, _ = run(tape, lo, hi, events, set(), tickets, book, "standard", skip=frozenset(excluded))
            static = round(totals["net"] - totals[f"top{count}"], 2)
            rows.append(
                dict(
                    count=count,
                    excluded=excluded,
                    static=static,
                    profit=state["profit"],
                    downstream=round(state["profit"] - static, 2),
                )
            )
        result[book] = rows
    return result


def random_control(
    tape: Tape, lo: int, hi: int, events: list[Event], tickets: dict[str, Row], target: float
) -> tuple[Row, list[Row]]:
    pool = eligible(events, tickets, hi)
    rng = random.Random(SEED)
    rows = []
    for trial in range(1, RANDOM_PATHS + 1):
        mask = {k: rng.choice(v) for k, v in pool.items()}
        state, _ = run(tape, lo, hi, events, set(), tickets, "C", "standard", null=mask)
        rows.append(
            dict(
                trial=trial,
                mask_sha256=digest(mask),
                **{
                    k: state[k]
                    for k in ("profit", "drawdown", "costs", "mean_exposure", "buys", "blocked", "retries", "open_lots")
                },
            )
        )
    values = [x["profit"] for x in rows]
    q = quantiles(values, n=40, method="inclusive")
    return dict(
        seed=SEED,
        paths=len(values),
        unique=len({x["mask_sha256"] for x in rows}),
        pool=len(pool),
        planned=len(pool),
        target=target,
        median=median(values),
        at_least=sum(v >= target for v in values),
        equal=values.count(target),
        low=q[0],
        high=q[-1],
        median_exposure=median(x["mean_exposure"] for x in rows),
    ), rows
