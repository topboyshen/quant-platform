"""Label large moves from endpoints, but require complete paths for day-level attribution."""

from __future__ import annotations

from statistics import fmean, median

from qp.research.horizon.outcomes import interval
from qp.research.leaders import HOLD
from qp.research.leaders.signals import Event
from qp.research.leaders.tape import Tape
from qp.research.personal.report import Row


def returns(ticket: Row, seats: list[Row]) -> Row:
    if (
        [x["code"] for x in seats] != ticket["codes"]
        or len(seats) != 3
        or any(len(x["opens"]) != HOLD + 1 for x in seats)
    ):
        raise ValueError("incomplete opening paths")

    def rise(i: int, j: int) -> list[float]:
        if any(x["opens"][i] is None or x["opens"][j] is None for x in seats):
            return []
        return [(s["opens"][j] - s["opens"][i]) / s["opens"][i] for s in seats]

    curve = [fmean(v) if (v := rise(0, i)) else None for i in range(1, HOLD + 1)]
    moves = [v - u if u is not None and v is not None else None for u, v in zip([0.0, *curve[:-1]], curve, strict=True)]
    whole = curve[-1]
    complete = None not in moves
    positive = sorted([(i + 1, x) for i, x in enumerate(moves) if x is not None and x > 0], key=lambda p: (-p[1], p[0]))
    best = positive[0][0] if complete and positive else None
    top = sum(v for _, v in positive[:3]) if complete else None
    tail = rise(ticket["confirmed"], HOLD) if ticket["confirmed"] else []
    edge = None
    if tail and ticket["ready"]:
        pos = ticket["codes"].index(ticket["keep"]["C"][0])
        edge = tail[pos] - fmean(v for i, v in enumerate(tail) if i != pos)
    return dict(
        curve=curve,
        moves=moves,
        whole=whole,
        big=round(whole, 14) >= 0.10 if whole is not None else None,
        complete=complete,
        best=best,
        top3=top,
        residual=whole - top if whole is not None and top is not None else None,
        tail=fmean(tail) if tail else None,
        edge=edge,
    )


def score(tape: Tape, e: Event, last: int, ticket: Row) -> tuple[Row, list[Row]]:
    indices = range(e.t + 1, e.t + HOLD + 2)
    seats = []
    for c in ticket["codes"]:
        prices = [q.adjusted_open if i <= last and (q := tape.quote(i, c)) else None for i in indices]
        seats.append(dict(event=e.key, code=c, opens=prices))
    return dict(ticket, dates=[tape.stamp(i) if i <= last else None for i in indices], **returns(ticket, seats)), seats


def compare(rows: list[Row], months: list[str] | None = None) -> Row:
    pairs = [(r["entry"][:7], r["edge"]) for r in rows if r["edge"] is not None]
    values = [v for _, v in pairs]
    count = len({m for m, _ in pairs})
    valid = [x for x in rows if x["whole"] is not None]
    result: Row = dict(
        events=len(rows),
        n=len(valid),
        big=sum(x["big"] for x in valid),
        pairs=len(pairs),
        wins=sum(v > 0 for v in values),
        edge=fmean(values) if values else None,
        sparse=len(pairs) < 10 or count < 4,
    )
    if months is None:
        return result
    full = [x for x in rows if x["complete"]]
    large = [x for x in full if x["big"]]
    profile = []
    for i in range(HOLD):
        moves = [r["moves"][i] for r in full]
        profile.append(
            dict(
                day=i + 1,
                n=len(full),
                mean=fmean(moves) if full else None,
                median=median(moves) if full else None,
                positive=sum(v > 0 for v in moves),
                big_mean=fmean(r["moves"][i] for r in large) if large else None,
                peaks=sum(x["best"] == i + 1 for x in large),
            )
        )
    result.update(
        complete=len(full),
        huge=sum(round(x["whole"], 14) >= 0.2 for x in valid),
        big_complete=len(large),
        mean=fmean(x["whole"] for x in full) if full else None,
        residual=fmean(x["residual"] for x in full) if full else None,
        big_mean=fmean(x["whole"] for x in large) if large else None,
        big_residual=fmean(x["residual"] for x in large) if large else None,
        triggered=sum(bool(x["confirmed"]) for x in rows),
        ready=sum(x["ready"] for x in rows),
        months=count,
        profile=profile,
        **interval(pairs, months),
    )
    return result


def describe(rows: list[Row], months: list[str]) -> tuple[dict[str, Row], list[Row]]:
    tests = {}
    checks = []
    for scope in ("admitted", "all"):
        pool = [r for r in rows if scope == "all" or r["admission"] == "admitted"]
        tests[scope] = compare(pool, months)
        for key in ("year", "group"):
            groups = [r["entry"][:4] if key == "year" else r["group"] for r in pool]
            for value in sorted(set(groups)):
                other = [x for x, v in zip(pool, groups, strict=True) if v != value]
                checks.append(dict(scope=scope, by="exclude_" + key, value=value, **compare(other)))
    return tests, checks
