"""Rank only the original eligible names, using information through the fifth close."""

from __future__ import annotations

from math import fsum, isfinite

from qp.research.leaders import MIN_MEMBERS, SEATS
from qp.research.leaders.signals import Event
from qp.research.leaders.tape import Tape
from qp.research.persistence import REVIEW
from qp.research.personal.report import Row
from qp.research.restart.portfolio import selected
from qp.research.trend.signals import digest

from . import PROTOCOL


def role(rank: int, size: int) -> str:
    return "old" if rank <= SEATS else "new" if rank <= size // 2 else "lag"


def evidence(tape: Tape, e: Event, code: str, size: int, mature: bool) -> Row:
    m = e.members[code]
    rank = m["early_rank"]
    x = tape.stocks.prices[code]
    end, split = e.t + REVIEW + 1, e.t + 1
    valid = mature and x.gaps[end] == x.gaps[split - REVIEW]
    return dict(
        code=code,
        name=m["name"],
        rank=rank,
        role=role(rank, size),
        valid=valid,
        rise=x.price[end - 1] / x.price[e.t] - 1 if valid else None,
        before=(x.traded[split] - x.traded[split - REVIEW]) * 1000 if valid else None,
        after=(x.traded[end] - x.traded[split]) * 1000 if valid else None,
        pre=None,
        post=None,
        place=None,
    )


def replace_codes(orders: list[str], pairs: list[Row]) -> list[str]:
    mapping = {x["out"]: x["into"] for x in pairs}
    return [mapping.get(c, c) for c in orders]


def decide(seats: list[Row], initial: list[str], pullbacks: list[str]) -> Row:
    size = len(seats)
    codes = [x["code"] for x in seats]
    if (
        size < MIN_MEMBERS
        or codes != sorted(set(codes))
        or sorted(x["rank"] for x in seats) != list(range(1, size + 1))
        or any(x["role"] != role(x["rank"], size) for x in seats)
        or [x["code"] for x in sorted(seats, key=lambda r: r["rank"])[:SEATS]] != initial
        or pullbacks != [c for c in initial if c in pullbacks]
    ):
        raise ValueError("unexpected original universe")
    pool = [x for x in seats if x["valid"]]
    for x in seats:
        values = (x["rise"], x["before"], x["after"])
        if x["valid"]:
            if not (all(isfinite(y) for y in values) and values[0] > -1 and min(values[1:]) > 0):
                raise ValueError("invalid close or turnover")
        elif any(y is not None for y in values):
            raise ValueError("unexpected observations for missing window")
        x.update(place=None, pre=None, post=None)
    a, b = (fsum(x[k] for x in pool) for k in ("before", "after"))
    pool.sort(key=lambda x: (-x["rise"], x["code"]))
    for i, x in enumerate(pool, 1):
        x.update(place=i, pre=x["before"] / a, post=x["after"] / b)
    needed = max(MIN_MEMBERS, (size * 4 + 4) // 5)
    old = [x for x in pool if x["role"] == "old"]
    rest = [x for x in pool if x["role"] != "old"]
    lag = [x for x in pool if x["role"] == "lag"]
    ready = len(pool) >= needed and len(old) == len(initial) and len(lag) >= SEATS
    pairs = []
    if ready:
        leaving = sorted(
            (x for x in old if x["place"] > SEATS and x["post"] < x["pre"]), key=lambda x: (x["rise"], x["code"])
        )
        arriving = [x for x in rest if x["place"] <= SEATS and x["rise"] > 0 and x["post"] > x["pre"]]
        pairs = [
            dict(out=u["code"], into=v["code"])
            for u, v in zip(leaving, arriving, strict=False)
            if v["rise"] > u["rise"]
        ]

    def top(rows: list[Row]) -> list[str]:
        return [x["code"] for x in rows[:SEATS]] if ready else initial

    orders = dict(
        H=replace_codes(initial, pairs),
        O=initial,
        M=top(pool),
        N=top(rest),
        L=top(lag),
        I=pullbacks,
        D=initial,
        K=initial,
    )
    return dict(
        eligible=size,
        valid=len(pool),
        needed=needed,
        ready=ready,
        trigger=bool(pairs),
        pairs=pairs,
        orders=orders,
        seats=seats,
    )


def freeze(tape: Tape, e: Event, parent: Row, last: int) -> Row:
    mature = e.t + REVIEW <= last
    codes = e.eligible()
    if (
        parent["origin"] != e.seal
        or parent["event"] != e.key
        or parent["signal"] != tape.stamp(e.t)
        or parent["review"] != (tape.stamp(e.t + REVIEW) if mature else None)
        or [x["code"] for x in parent["seats"]] != list(e.picks["A"])
    ):
        raise ValueError("wrong event or date")
    record = {
        k: parent[k]
        for k in (
            "event",
            "signal",
            "entry",
            "review",
            "etf",
            "name",
            "group",
            "origin",
            "admission",
            "regime",
            "candidate",
        )
    }
    seats = [evidence(tape, e, c, len(codes), mature) for c in codes]
    record.update(protocol=PROTOCOL, **decide(seats, list(e.picks["A"]), list(selected(parent, "I"))))
    record["seal"] = digest(record)
    return record
