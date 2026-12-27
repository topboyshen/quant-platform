"""Original capacity, lot accounting and expiry, with separate early and late instructions."""

from __future__ import annotations

import random
from collections import defaultdict
from statistics import median, quantiles

from qp.research.leaders.signals import Event
from qp.research.leaders.tape import Tape
from qp.research.persistence import REVIEW
from qp.research.personal.report import Row
from qp.research.restart import CHECK
from qp.research.restart.portfolio import FixedExpiry, selected
from qp.research.return_sources.diagnostics import SEED
from qp.research.rotation.portfolio import Ledger
from qp.research.trend.signals import digest

from . import BOOKS, CASES, RANDOM_PATHS


def offset(book: str, case: str) -> int:
    return (CHECK if book == "S" else REVIEW) + 1 + int(case == "lag_all" or (case == "delay" and book == "P"))


def pool_for(events: list[Event], tickets: dict[str, Row], hi: int) -> tuple[list[tuple[str, str]], int]:
    valid = [e for e in events if e.t + REVIEW + 1 <= hi]
    return (
        [(e.key, c) for e in valid for c in selected(tickets[e.key], "I")],
        sum(len(selected(tickets[e.key], "P")) for e in valid),
    )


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
    null: set[tuple[str, str]] | None = None,
) -> tuple[Row, Ledger]:
    if lo < 1 or hi < lo or len({e.key for e in events}) != len(events):
        raise ValueError("invalid clock or duplicate admission")
    if book not in BOOKS or case not in CASES:
        raise ValueError("unknown account or stress")
    # Reuse the three-slot engine with its original sizing and a fixed twentieth holding day.
    acc = FixedExpiry(tape, "A", case, draw, trace)
    acc.adverse = book == "P" and case == "adverse"
    if null is not None:
        pool, n = pool_for(events, tickets, hi)
        if book != "P" or case != "standard" or draw or len(null) != n or not null.issubset(pool):
            raise ValueError("invalid random comparison")
    schedule: dict[int, list[Event]] = defaultdict(list)
    for e in events:
        ticket = tickets[e.key]
        if (
            not lo <= e.t + 1 <= hi
            or ticket["origin"] != e.seal
            or ticket["signal"] != tape.stamp(e.t)
            or tuple(s["code"] for s in ticket["seats"]) != e.picks["A"]
            or (book == "S" and not set(ticket["delayed"]) <= set(selected(ticket, "I")))
        ):
            raise ValueError("shifted roster or clock")
        at = e.t + offset(book, case)
        if at > hi:
            continue
        if null is not None:
            chosen = tuple(c for c in e.picks["A"] if (e.key, c) in null)
        elif book == "S":
            chosen = ticket["delayed"]
        else:
            chosen = selected(ticket, book)
        acc.excluded[e.key] = tuple(c for c in e.picks["A"] if c not in chosen)
        schedule[at].append(e)
    for i in range(lo, hi + 1):
        acc.advance(i, schedule.get(i, []), i in ends or i == hi, i in ends, None)
    return acc.summary(), acc.journal


def random_control(
    tape: Tape, lo: int, hi: int, events: list[Event], tickets: dict[str, Row], target: float
) -> tuple[Row, list[Row]]:
    rng = random.Random(SEED)
    pool, planned = pool_for(events, tickets, hi)
    rows = []
    for trial in range(1, RANDOM_PATHS + 1):
        chosen = set(rng.sample(pool, planned))
        state, _ = run(tape, lo, hi, events, set(), tickets, "P", "standard", null=chosen)
        rows.append(
            dict(
                trial=trial,
                mask_sha256=digest(sorted(chosen)),
                **{
                    k: state[k]
                    for k in ("profit", "drawdown", "costs", "mean_exposure", "buys", "blocked", "retries", "open_lots")
                },
            )
        )
    values = [r["profit"] for r in rows]
    q = quantiles(values, n=40, method="inclusive")
    return dict(
        seed=SEED,
        paths=len(values),
        unique=len({r["mask_sha256"] for r in rows}),
        planned=planned,
        pool=len(pool),
        target=target,
        median=median(values),
        at_least=sum(v >= target for v in values),
        equal=values.count(target),
        low=q[0],
        high=q[-1],
        median_exposure=median(r["mean_exposure"] for r in rows),
    ), rows
