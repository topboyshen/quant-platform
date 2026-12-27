"""Decide at the original close, fifth close and tenth close. No forward labels here."""

from __future__ import annotations

from math import fsum

from qp.research.leaders import HOLD
from qp.research.leaders.signals import Event
from qp.research.leaders.tape import Tape
from qp.research.persistence import REVIEW
from qp.research.persistence.signals import last_six
from qp.research.personal.report import Row
from qp.research.rotation.signals import Ticket, change, fund, industry
from qp.research.trend.signals import BENCH, digest

from . import BOOKS, CHECK, PROTOCOL


def orders(
    regime: str, pullback: bool | None, repair: bool | None, lead: bool, gain: float | None, ratio: float | None
) -> list[str]:
    first = regime in ("split", "fade") and pullback is True
    take = first and repair is True
    flags = dict(
        S=take,
        W=first,
        I=first,
        A=True,
        H=take and lead and gain is not None and gain > 0,
        V=take and ratio is not None and ratio > 1,
    )
    return [k for k in BOOKS if flags[k]]


def activity(tape: Tape, e: Event) -> float | None:
    amounts = []
    for i in range(e.t + 1, e.t + CHECK + 1):
        bar = tape.market.bars.get(tape.stocks.dates[i], {}).get(e.etf)
        if bar is None or not bar.amount > 0 or not bar.volume > 0:
            return None
        amounts.append(bar.amount)
    return fsum(amounts[REVIEW:]) / fsum(amounts[:REVIEW])


def freeze(tape: Tape, e: Event, ticket: Ticket, last: int, admission: str) -> tuple[Row, list[Row]]:
    def date(n: int) -> str | None:
        return tape.stamp(e.t + n) if e.t + n <= last else None

    def prices(code: str) -> list[float]:
        if e.t + CHECK > last:
            return []
        window = last_six(tape.stocks.prices[code], e.t + CHECK)
        return window[0] if window is not None else []

    picks = e.picks["A"]
    old = {r["code"]: r for r in ticket.rows}
    if (
        (date(REVIEW) is not None and tuple(old) != picks)
        or (date(REVIEW) is None and old)
        or any(r["origin"] != e.seal or r["asof"] != date(REVIEW) for r in ticket.rows)
    ):
        raise ValueError("misaligned original review")
    first = ticket.rows[0]["regime"] if ticket.rows else "unknown"
    peers = {c: prices(c) for c in e.eligible() if c not in picks}
    ready = e.t + CHECK <= last
    evidence = industry(
        fund(tape, e.t + REVIEW, e.etf) if ready else [], fund(tape, e.t + REVIEW, BENCH) if ready else [], peers
    )
    ratio = activity(tape, e) if ready else None
    state = evidence.pop("regime")
    repair = None if state == "unknown" else state == "continue"
    lead = evidence["market"] is not None and evidence["sector"] is not None and evidence["sector"] > evidence["market"]
    seats = []
    for c in picks:
        prev = old.get(c, {})
        series = prices(c)
        gain = change(series)
        pull = prev.get("pullback")
        seats.append(
            dict(
                code=c,
                name=e.members[c]["name"],
                parent=prev.get("seal"),
                pullback=pull,
                first=prev.get("ret5"),
                second=gain,
                prices=series,
                orders=orders(first, pull, repair, lead, gain, ratio),
            )
        )
    pulls = sum(r["pullback"] is True for r in seats)
    kind = (
        "incomplete"
        if any(r["pullback"] is None for r in seats)
        else "all"
        if pulls == 3
        else "partial"
        if pulls
        else "none"
    )
    row: Row = dict(
        event=e.key,
        origin=e.seal,
        protocol=PROTOCOL,
        signal=date(0),
        entry=date(1),
        review=date(REVIEW),
        check=date(CHECK),
        start=date(CHECK + 1),
        end=date(HOLD + 1),
        admission=admission,
        group=e.group,
        etf=e.etf,
        name=tape.market.names[e.etf],
        regime=first,
        second=state,
        **evidence,
        volume_ratio=ratio,
        pulls=pulls,
        kind=kind,
        confirmed=repair,
        candidate=any("W" in s["orders"] for s in seats),
        seats=seats,
    )
    row["seal"] = digest(row)
    return row, [dict(event=e.key, code=c, prices=p, second=change(p)) for c, p in peers.items()]
