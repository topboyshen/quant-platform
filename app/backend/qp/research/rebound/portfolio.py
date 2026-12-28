"""Release the order only after its own review. Keep the original reservation even after selling."""

from __future__ import annotations

import random
from collections import defaultdict
from statistics import median, quantiles

from qp.research.leaders.signals import Event
from qp.research.leaders.tape import Tape
from qp.research.persistence.attribution import cents
from qp.research.personal.report import Row
from qp.research.restart.portfolio import FixedExpiry
from qp.research.return_sources.diagnostics import SEED
from qp.research.rotation.portfolio import Ledger
from qp.research.trend.signals import digest

from . import CASES, FIRST, RANDOM_PATHS, SECOND


def pool(events: list[Event], tickets: dict[str, Row], hi: int) -> tuple[list[str], int]:
    names = [e.key for e in events if e.t + FIRST + 1 <= hi and tickets[e.key]["eligible"]]
    return names, sum(tickets[key]["state"] == "coil" for key in names)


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
    null: set[str] | None = None,
    flip: str | None = None,
) -> tuple[Row, Ledger]:
    if (
        lo < 1
        or hi < lo
        or book not in ("B", "L", "I", "F", "A")
        or case not in CASES
        or len({e.key for e in events}) != len(events)
    ):
        raise ValueError("invalid clock or book")
    if (later is not None) != (book in ("F", "A")):
        raise ValueError("day sixteen is reserved for secondary comparisons")
    if null is not None or flip is not None:
        names, n = pool(events, tickets, hi)
        if (
            book != "B"
            or case != "standard"
            or draw
            or (null is not None and (flip is not None or len(null) != n or not null.issubset(names)))
            or (flip is not None and flip not in names)
        ):
            raise ValueError("invalid counterfactual")
    acc = FixedExpiry(tape, "A", case, draw, trace)
    acc.adverse = case == "adverse" and book == "B"
    lag = int(case == "lag_all")
    delay = lag + int(case == "delay" and book == "B")
    entries: dict[int, list[Event]] = defaultdict(list)
    first: dict[int, list[Event]] = defaultdict(list)
    second: dict[int, list[Event]] = defaultdict(list)
    for e in events:
        x = tickets[e.key]
        if (
            not lo <= e.t + 1 <= hi
            or x["origin"] != e.seal
            or x["event"] != e.key
            or x["signal"] != tape.stamp(e.t)
            or tuple(x["codes"]) != e.picks["A"]
        ):
            raise ValueError("changed opening roster")
        entries[e.t + 1 + lag].append(e)
        first[e.t + FIRST].append(e)
    for i in range(lo, hi + 1):
        acc.advance(i, entries.get(i, []), i in ends or i == hi, i in ends, None)
        for e in first.get(i, []):
            x = tickets[e.key]
            if x["asof"] != tape.stamp(i) or x["eligible"] != (x["state"] in ("coil", "weak")):
                raise ValueError("shifted day eleven")
            if not x["eligible"]:
                continue
            keep = x["state"] == "coil"
            if book == "I":
                keep = not keep
            elif book == "L":
                keep = False
            elif book == "A":
                keep = True
            if null is not None:
                keep = e.key in null
            if e.key == flip:
                keep = not keep
            if not keep:
                acc.due[i + 1 + delay].append((e.key, e.picks["A"]))
            elif later is not None:
                second[e.t + SECOND].append(e)
        if later is not None:
            for e in second.get(i, []):
                y = later[e.key]
                if y["asof"] != tape.stamp(i) or y["prior"] != tickets[e.key]["seal"] or y["event"] != e.key:
                    raise ValueError("shifted confirmation")
                if y["active"] is False:
                    acc.due[i + 1 + delay].append((e.key, e.picks["A"]))
    return acc.summary(), acc.journal


def influence(tape: Tape, lo: int, hi: int, events: list[Event], tickets: dict[str, Row], base: Row) -> list[Row]:
    rows = []
    pnl = {r["event"]: cents(r["B"]) for r in base["attribution"]}
    for key in pool(events, tickets, hi)[0]:
        state, j = run(tape, lo, hi, events, set(), tickets, "B", "standard", trace=True, flip=key)
        direct = sum(cents(h["net"]) for h in j.holdings if h["event"] == key) - pnl[key]
        total = cents(state["profit"]) - cents(base["stats"]["B"]["profit"])
        rows.append(
            dict(
                event=key,
                state=tickets[key]["state"],
                profit=state["profit"],
                difference=total / 100,
                direct=direct / 100,
                downstream=(total - direct) / 100,
                versus=(cents(state["profit"]) - cents(base["stats"]["K"]["profit"])) / 100,
            )
        )
    return rows


def random_control(
    tape: Tape, lo: int, hi: int, events: list[Event], tickets: dict[str, Row], target: float
) -> tuple[Row, list[Row]]:
    names, n = pool(events, tickets, hi)
    rng = random.Random(SEED)
    rows = []
    for trial in range(1, RANDOM_PATHS + 1):
        kept = set(rng.sample(names, n))
        state, _ = run(tape, lo, hi, events, set(), tickets, "B", "standard", null=kept)
        rows.append(
            dict(
                trial=trial,
                mask_sha256=digest(sorted(kept)),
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
