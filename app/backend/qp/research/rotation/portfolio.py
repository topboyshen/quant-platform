"""Only review orders vary. Original integer-fen accounting, reservations and sell retries are inherited."""

from __future__ import annotations

import random
from collections import defaultdict
from dataclasses import dataclass, field
from statistics import median, quantiles

from qp.research.leaders.account import Journal
from qp.research.leaders.execution import value
from qp.research.leaders.signals import Event
from qp.research.leaders.tape import Tape
from qp.research.persistence import REVIEW
from qp.research.persistence.portfolio import Masks, Portfolio, aligned
from qp.research.personal.report import Row
from qp.research.return_sources.diagnostics import SEED
from qp.research.trend.signals import digest

from . import BOOKS, CASES, CONTROLS, RANDOM_PATHS
from .signals import Ticket


@dataclass
class Ledger(Journal):
    post_open: list[int] = field(default_factory=list)


class Account(Portfolio):
    journal: Ledger

    def __init__(self, tape: Tape, book: str, case: str, draw: bool, trace: bool):
        if book not in BOOKS or case not in CASES:
            raise ValueError("unknown ledger")
        pricing = case if case == "double" else "standard"
        super().__init__(tape, "F" if book == "F" else "A", pricing, draw=draw, trace=trace)
        self.journal = Ledger()
        self.adverse = case == "adverse" and book == "R"
        self.late = case == "lag_all"

    def mark(self) -> int:
        if self.trace:
            total = 0
            for c, lot in self.lots.items():
                q = self.tape.quote(self.i, c)
                total += value(lot.qty, q.opening) if q else lot.invested()
            self.journal.post_open.append(total)
        return super().mark()


def delay(book: str, case: str) -> int:
    return int(case == "review_all" or (case == "delay" and book == "R"))


def validate_mask(events: list[Event], tickets: dict[str, Ticket], control: str, mask: Masks) -> None:
    if control not in CONTROLS or set(mask) != {e.key for e in events}:
        raise ValueError("invalid random comparison")
    total = 0
    for e in events:
        ticket = tickets[e.key]
        n = len(ticket.exit("R"))
        chosen = mask[e.key]
        allowed = e.picks["A"] if control == "within" else ticket.exit("B")
        if (
            len(set(chosen)) != len(chosen)
            or not set(chosen) <= set(allowed)
            or (control == "within" and n != len(chosen))
        ):
            raise ValueError("ineligible mask")
        total += len(chosen) - n
    if total:
        raise ValueError("different size")


def run(
    tape: Tape,
    lo: int,
    hi: int,
    events: list[Event],
    ends: set[int],
    tickets: dict[str, Ticket],
    book: str,
    case: str,
    *,
    draw: bool = False,
    trace: bool = False,
    null: tuple[str, Masks] | None = None,
) -> tuple[Row, Ledger]:
    if lo < 1 or hi < lo or len({e.key for e in events}) != len(events):
        raise ValueError("invalid clock or duplicate admission")
    acc = Account(tape, book, case, draw, trace)
    reviewable = [e for e in events if e.t + REVIEW + 1 + delay(book, case) <= hi]
    if null is not None:
        if book != "R" or case != "standard" or draw:
            raise ValueError("random comparison outside standard regime")
        validate_mask(reviewable, tickets, *null)
    schedule: dict[int, list[Event]] = defaultdict(list)
    for e in events:
        if not lo <= e.t + 1 <= hi:
            raise ValueError("entry outside the window")
        schedule[e.t + 1 + int(acc.late)].append(e)
    for e in reviewable:
        ticket = tickets[e.key]
        if not aligned(tape, e, ticket.rows, REVIEW):
            raise ValueError("review not aligned with original seats")
        at = e.t + 1 + REVIEW + delay(book, case)
        acc.due[at].append((e.key, ticket.exit(book) if null is None else null[1][e.key]))
    for i in range(lo, hi + 1):
        acc.advance(i, schedule.get(i, []), i in ends or i == hi, i in ends, None)
    for e in schedule.get(hi + 1, []):
        for code in e.picks[acc.book]:
            acc.issue("clock", e.key, code, "late_beyond_window")
    return acc.summary(), acc.journal


def random_control(
    tape: Tape, lo: int, hi: int, events: list[Event], tickets: dict[str, Ticket], control: str, target: float
) -> tuple[Row, list[Row]]:
    seed = SEED + CONTROLS.index(control)
    rng = random.Random(seed)
    reviewable = [e for e in events if e.t + REVIEW + 1 <= hi]
    counts = {e.key: len(tickets[e.key].exit("R")) for e in reviewable}
    pool = [(e.key, c) for e in reviewable for c in tickets[e.key].exit("B")]
    planned = sum(counts.values())
    rows = []
    for trial in range(1, RANDOM_PATHS + 1):
        if control == "within":
            mask = {e.key: tuple(rng.sample(e.picks["A"], counts[e.key])) for e in reviewable}
        else:
            chosen = set(rng.sample(pool, planned))
            mask = {e.key: tuple(c for c in e.picks["A"] if (e.key, c) in chosen) for e in reviewable}
        state, _ = run(tape, lo, hi, events, set(), tickets, "R", "standard", null=(control, mask))
        rows.append(
            dict(
                control=control,
                trial=trial,
                mask_sha256=digest({k: sorted(v) for k, v in mask.items()}),
                **{
                    k: state[k]
                    for k in ("profit", "drawdown", "costs", "mean_exposure", "buys", "blocked", "retries", "open_lots")
                },
            )
        )
    values = [r["profit"] for r in rows]
    q = quantiles(values, n=40, method="inclusive")
    return dict(
        control=control,
        seed=seed,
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
