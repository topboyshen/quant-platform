"""The fifth close is a hard cutoff. Inputs are the first review and its fixed peer window."""

from __future__ import annotations

from math import fsum, isfinite
from statistics import fmean

from qp.research.leaders.signals import Event
from qp.research.leaders.tape import Tape
from qp.research.persistence import REVIEW
from qp.research.personal.report import Row
from qp.research.rotation.signals import Ticket, change, coverage, state
from qp.research.trend.signals import digest

from . import BOOKS, PROTOCOL


def breadth(peers: dict[str, list[float]]) -> Row:
    # Require a constant denominator across the two daily advances and the five-day review.
    valid = [p for p in peers.values() if change(p) is not None]
    need = coverage(len(peers))
    d4 = sum(p[-2] > p[-3] for p in valid)
    d5 = sum(p[-1] > p[-2] for p in valid)
    ready = len(valid) >= need
    return dict(
        eligible=len(peers),
        valid=len(valid),
        needed=need,
        up4=d4,
        up5=d5,
        peer_day=fmean(p[-1] / p[-2] - 1 for p in valid) if ready else None,
        improving=d5 > d4 if ready else None,
        universe=digest(peers),
    )


def activity(amounts: list[float]) -> float | None:
    if len(amounts) != REVIEW or not all(isfinite(v) and v > 0 for v in amounts):
        return None
    return amounts[-1] * (REVIEW - 1) / fsum(amounts[:-1])


def decide(regime: str, prices: list[float], evidence: Row, ratio: float | None) -> Row:
    first = change(prices)
    pull = None if first is None else first < 0
    day = prices[-1] / prices[-2] - 1 if prices else None
    peer = evidence["peer_day"]
    leader = None if day is None or peer is None else day > 0 and day > peer
    screen = regime in ("fade", "split") and pull is True
    turning = screen and leader is True
    improving = screen and evidence["improving"] is True
    primary = turning and improving
    flags = dict(P=primary, I=screen, R=turning, B=improving, V=primary and ratio is not None and ratio > 1)
    return dict(first=first, day=day, pullback=pull, leader=leader, orders=[b for b in BOOKS if flags.get(b)])


def freeze(tape: Tape, e: Event, old: Ticket, peers: dict[str, list[float]], last: int, admission: str) -> Row:
    ready = e.t + REVIEW <= last
    picks = e.picks["A"]
    expected = set(e.eligible()).difference(picks)
    prior = {r["code"]: r for r in old.rows}
    asof = tape.stamp(e.t + REVIEW) if ready else None
    if (
        set(peers) != expected
        or len(picks) != 3
        or len(expected) + 3 != len(e.eligible())
        or tuple(prior) != (picks if ready else ())
        or (not ready and any(peers.values()))
        or any(r["origin"] != e.seal or r["asof"] != asof for r in old.rows)
    ):
        raise ValueError("displaced roster or fifth close")
    sector = old.rows[0]["sector"] if ready else None
    market = old.rows[0]["market"] if ready else None
    info = breadth(peers)
    regime = state(
        sector,
        len(peers),
        sum(p[-1] > p[0] for p in peers.values() if p),
        sum(p[-1] < p[0] for p in peers.values() if p),
        info["valid"],
    )
    if any(r["regime"] != regime or r["universe"] != info["universe"] for r in old.rows):
        raise ValueError("inconsistent first-pass evidence")
    amounts: list[float] = []
    if ready:
        for i in range(e.t + 1, e.t + REVIEW + 1):
            bar = tape.market.bars.get(tape.stocks.dates[i], {}).get(e.etf)
            if bar is None or not bar.volume > 0:
                amounts = []
                break
            amounts.append(bar.amount)
    ratio = activity(amounts)
    seats = []
    for c in picks:
        parent = prior.get(c, {})
        prices = parent.get("prices", [])
        choice = decide(regime, prices, info, ratio)
        if choice["pullback"] != parent.get("pullback"):
            raise ValueError("parent pullback mismatch")
        seats.append(dict(code=c, name=e.members[c]["name"], parent=parent.get("seal"), prices=prices, **choice))
    pulls = sum(s["pullback"] is True for s in seats)
    kind = (
        "incomplete"
        if any(s["pullback"] is None for s in seats)
        else "all"
        if pulls == 3
        else "partial"
        if pulls
        else "none"
    )
    record: Row = dict(
        event=e.key,
        protocol=PROTOCOL,
        origin=e.seal,
        group=e.group,
        etf=e.etf,
        name=tape.market.names[e.etf],
        admission=admission,
        signal=tape.stamp(e.t),
        entry=tape.stamp(e.t + 1),
        review=asof,
        regime=regime,
        sector=sector,
        market=market,
        amounts=amounts,
        volume_ratio=ratio,
        **info,
        pulls=pulls,
        kind=kind,
        seats=seats,
        candidate=any("I" in s["orders"] for s in seats),
        trigger=any("P" in s["orders"] for s in seats),
    )
    record["seal"] = digest(record)
    return record
