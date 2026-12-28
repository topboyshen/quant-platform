"""Compare only the original seats at the first confirmed sector fade."""

from __future__ import annotations

from qp.research.horizon.signals import clocks
from qp.research.leaders.signals import Event
from qp.research.leaders.tape import Tape
from qp.research.personal.report import Row
from qp.research.trend.signals import digest

from . import PROTOCOL


def decide(codes: list[str], strength: list[float | None], confirmed: int | None) -> Row:
    if len(set(codes)) != 3 or len(codes) != 3 or len(strength) != 3 or confirmed not in (None, 10, 15):
        raise ValueError("invalid seats or review")
    values = {c: v for c, v in zip(codes, strength, strict=True) if v is not None}
    if confirmed is None and values:
        raise ValueError("ranks require a confirmed fade")
    if len(values) < 3:
        return dict(ready=False, keep={k: codes[:] for k in ("C", "W", "E")})
    ranked = sorted(codes, key=lambda c: (-values[c], c))
    return dict(ready=True, keep=dict(C=ranked[:1], W=ranked[-1:], E=[c for c in codes if values[c] > 0]))


def freeze(tape: Tape, e: Event, parent: Row, last: int) -> Row:
    if (
        e.seal != parent["origin"]
        or e.key != parent["event"]
        or tape.stamp(e.t) != parent["signal"]
        or tuple(parent["codes"]) != e.picks["A"]
        or clocks(parent["reviews"]) != (parent["first"], parent["confirmed"])
        or any(e.t + v["offset"] > last or v["asof"] != tape.stamp(e.t + v["offset"]) for v in parent["reviews"])
    ):
        raise ValueError("changed review or original roster")
    at = parent["confirmed"]

    def measure(c: str) -> float | None:
        if at is None:
            return None
        s = tape.stocks.prices[c]
        if s.gaps[e.t + at + 1] != s.gaps[e.t]:
            return None
        return s.price[e.t + at] / s.price[e.t] - 1

    values = [measure(c) for c in parent["codes"]]
    record = {k: v for k, v in parent.items() if k not in ("seal", "protocol")}
    record.update(prior=parent["seal"], protocol=PROTOCOL, strength=values, **decide(parent["codes"], values, at))
    return dict(record, seal=digest(record))
