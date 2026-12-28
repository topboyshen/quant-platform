"""Admit first, process the auction, then release a fully sold group for the next session."""

from __future__ import annotations

import random
from collections import defaultdict
from dataclasses import dataclass, field
from statistics import median, quantiles

from qp.research.horizon.portfolio import Log as HorizonLog
from qp.research.leaders import HOLD, SLOTS
from qp.research.leaders.signals import Event, allocate
from qp.research.leaders.tape import Tape
from qp.research.personal.report import Row
from qp.research.rebound import FIRST, SECOND
from qp.research.restart.portfolio import FixedExpiry
from qp.research.return_sources.diagnostics import SEED
from qp.research.trend.signals import digest

from . import BOOKS, CASES, GRID_CASES, RANDOM_PATHS, REUSE, WAIT
from .outcomes import red


@dataclass
class Log(HorizonLog):
    saved: dict[str, int] = field(default_factory=dict)


def pool(events: list[Event], hi: int, tickets: dict[str, Row]) -> tuple[list[str], int]:
    keys = [e.key for e in events if e.picks and e.t + 1 + HOLD <= hi and tickets[e.key]["votes"] is not None]
    return keys, sum(tickets[k]["eligible"] for k in keys)


def first_order(
    book: str, ticket: Row, extra: int, *, null: set[str] | None = None, omit: str | None = None
) -> int | None:
    """Return a signal-relative opening offset. No second review or outcome is accepted."""
    if book in ("U", "V"):
        return SECOND + 1
    if book == "K" or ticket["event"] == omit:
        return None
    active = ticket["eligible"] if null is None else ticket["event"] in null
    if not active:
        return None
    if book in ("R", "W"):
        return FIRST + 1 + extra
    if book in ("L", "X") or (book == "B" and ticket["state"] == "weak"):
        return FIRST + 1
    return None


def release(log: Log, reserved: dict[str, Event], flat: set[str], i: int, hi: int, next_day: str) -> None:
    """Actual sale of all previously funded positions, never a planned or failed order."""
    for group, e in list(reserved.items()):
        remaining = min(hi + 1, e.t + 1 + HOLD) - (i + 1)
        if e.key in flat and remaining > 0:
            log.released[e.key] = next_day
            log.saved[e.key] = remaining
            del reserved[group]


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
    later: dict[str, Row] | None = None,
    extra: int = WAIT,
    null: set[str] | None = None,
    omit: str | None = None,
) -> tuple[Row, Log]:
    if lo < 1 or lo > hi or book not in BOOKS or case not in CASES or (later is not None) != (book in ("S", "A")):
        raise ValueError("wrong book or evidence")
    plan = allocate(events, lo, hi)
    if len(plan) != len(events):
        raise ValueError("foreign entry")
    if (
        type(extra) is not int
        or not 0 <= extra <= 9
        or (extra != WAIT and (book not in ("R", "W") or case not in GRID_CASES or draw))
    ):
        raise ValueError("invalid waiting interval")
    randomized: set[str] = set()
    if null is not None or omit is not None:
        if book != "R" or case != "standard" or draw or extra != WAIT:
            raise ValueError("invalid counterfactual")
        if null is not None:
            names, n = pool(events, hi, tickets)
            randomized = set(names)
            if omit is not None or len(null) != n or not null <= randomized:
                raise ValueError("invalid placebo")
        elif omit not in {e.key for e in events if e.picks and tickets[e.key]["eligible"] and e.t + SECOND + 1 <= hi}:
            raise ValueError("invalid single change")
    acc = FixedExpiry(tape, "A", case, draw, trace)
    log = Log()
    acc.journal = log
    acc.adverse = book == "R" and case == "adverse"
    lag = int(case == "lag_all")
    delay = lag + int(case == "delay" and book == "R")
    reuse = book in REUSE
    reserved: dict[str, Event] = {}
    signals: dict[int, list[Event]] = defaultdict(list)
    entries: dict[int, list[Event]] = defaultdict(list)
    first: dict[int, list[Event]] = defaultdict(list)
    second: dict[int, list[Event]] = defaultdict(list)
    for e in events:
        if e.common >= 5 and e.picks:
            signals[e.t + 1].append(e)
    for i in range(lo, hi + 1):
        for e in signals.get(i, []):
            reserved = {g: s for g, s in reserved.items() if s.t + 1 + HOLD > i}
            if e.group in reserved or len(reserved) >= SLOTS:
                continue
            ticket = tickets[e.key]
            if (
                ticket["event"] != e.key
                or ticket["origin"] != e.seal
                or ticket["signal"] != tape.stamp(e.t)
                or tuple(ticket["codes"]) != e.picks["A"]
            ):
                raise ValueError("unbound roster")
            reserved[e.group] = e
            log.admitted.add(e.key)
            entries[i + lag].append(e)
            first[e.t + FIRST].append(e)
        held = {p.event for p in acc.lots.values()} if reuse else set()
        acc.advance(i, entries.get(i, []), i in ends or i == hi, i in ends, None)
        for e in first.get(i, []):
            x = tickets[e.key]
            if x["asof"] != tape.stamp(i) or x["eligible"] != (x["state"] in ("coil", "weak")):
                raise ValueError("shifted day eleven")
            if later is not None and x["eligible"]:
                second[e.t + SECOND].append(e)
            offset = first_order(book, x, extra, null=null if e.key in randomized else None, omit=omit)
            if offset is not None and offset + delay < 1 + HOLD:
                acc.due[e.t + offset + delay].append((e.key, e.picks["A"]))
        if later is not None:
            for e in second.get(i, []):
                y = later[e.key]
                if y["asof"] != tape.stamp(i) or y["prior"] != tickets[e.key]["seal"] or y["event"] != e.key:
                    raise ValueError("shifted day sixteen")
                if (book == "S" and red(y) is True) or (book == "A" and y["active"] is False):
                    acc.due[i + 1 + delay].append((e.key, e.picks["A"]))
        if held and i < hi:
            flat = held.difference(p.event for p in acc.lots.values())
            if flat:
                release(log, reserved, flat, i, hi, tape.stamp(i + 1))
    if not reuse and log.admitted != {key for key, reason in plan.items() if reason == "admitted"}:
        raise ValueError("changed original admissions")
    return acc.summary(), log


def random_control(
    tape: Tape, lo: int, hi: int, events: list[Event], tickets: dict[str, Row], target: float
) -> tuple[Row, list[Row]]:
    names, n = pool(events, hi, tickets)
    rng = random.Random(SEED)
    rows = []
    for trial in range(1, RANDOM_PATHS + 1):
        chosen = set(rng.sample(names, n))
        state, log = run(tape, lo, hi, events, set(), tickets, "R", "standard", null=chosen)
        rows.append(
            dict(
                trial=trial,
                mask_sha256=digest(sorted(chosen)),
                admitted=len(log.admitted),
                freed=len(log.released),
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
        paths=len(rows),
        unique=len({x["mask_sha256"] for x in rows}),
        pool=len(names),
        planned=n,
        target=target,
        median=median(values),
        at_least=sum(v >= target for v in values),
        equal=values.count(target),
        low=q[0],
        high=q[-1],
        median_exposure=median(x["mean_exposure"] for x in rows),
    ), rows
