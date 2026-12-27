"""Price labels after the recorded action date, at the original eligible universe, for every seat."""

from __future__ import annotations

import math
from statistics import fmean

from qp.research.leaders.signals import Event
from qp.research.leaders.tape import Tape
from qp.research.personal.report import Row

from . import HORIZONS, MIN_PEERS
from .signals import Instructions


def path(tape: Tape, c: str, lo: int, hi: int, opening: float | None) -> Row:
    if lo >= hi:
        raise ValueError("nonpositive horizon")
    closes = [q.adjusted for j in range(lo, hi) if (q := tape.quote(j, c)) is not None]
    low = high = None
    if opening is not None and len(closes) == hi - lo:
        low = min(closes) / opening - 1
        high = max(closes) / opening - 1
    return dict(
        closes=len(closes),
        worst=low,
        best=high,
        severe=None if low is None or opening is None else min(closes) <= opening * 0.9,
    )


def labels(
    tape: Tape, e: Event, instructions: Instructions, offset: int, horizon: int, last: int, admission: str
) -> tuple[list[Row], list[Row]]:
    if (offset, horizon) not in HORIZONS:
        raise ValueError("invalid observation period")
    start = e.t + offset + 1
    end = start + horizon
    signals = instructions.review if offset else instructions.first
    if start - 1 > last:
        if signals:
            raise ValueError("premature signal")
        return [], []
    if not signals or any(x["asof"] != tape.stamp(start - 1) for x in signals):
        raise ValueError("missing or displaced evidence")
    group: list[Row] = []
    values = {}
    starts = {}
    for code in e.eligible():
        a = tape.quote(start, code) if start <= last else None
        b = tape.quote(end, code) if end <= last else None
        left = a.adjusted_open if a else None
        right = b.adjusted_open if b else None
        change = None
        if left is not None and right is not None:
            change = right / left - 1
            values[code] = change
        starts[code] = left
        group.append(
            dict(event=e.key, offset=offset, horizon=horizon, code=code, open0=left, open1=right, change=change)
        )
    ranks = {c: i + 1 for i, c in enumerate(sorted(values, key=lambda c: (-values[c], c)))}
    n = len(ranks)
    usable = n >= MIN_PEERS
    for row in group:
        row["rank"] = ranks.get(row["code"]) if usable else None
    center = fmean(values.values()) if usable else None
    result = []
    first = {x["code"]: x["state"] for x in instructions.first}
    for r in signals:
        c = r["code"]
        reason = "censored" if end > last else "missing" if c not in values else "thin" if not usable else ""
        pos = None if reason else ranks[c]
        ret = values.get(c)
        excursion = (
            path(tape, c, start, end, starts[c])
            if end <= last
            else dict(closes=None, worst=None, best=None, severe=None)
        )
        cutoff = math.ceil(n / 10)
        result.append(
            dict(
                event=e.key,
                group=e.group,
                admission=admission,
                slot=r["slot"],
                code=c,
                offset=offset,
                horizon=horizon,
                entry=tape.stamp(e.t + 1),
                asof=r["asof"],
                start=tape.stamp(start) if start <= last else None,
                end=tape.stamp(end) if end <= last else None,
                score=r["score"],
                state=r["state"],
                first=first[c],
                warn=r["warn"],
                forecast=r["seal"],
                matched=n,
                reason=reason,
                change=ret,
                ew=center,
                relative=ret - center if center is not None and ret is not None else None,
                rank=pos,
                top=pos <= 3 if pos is not None else None,
                bottom=pos > n - 3 if pos is not None else None,
                upper=pos <= cutoff if pos is not None else None,
                lower=pos > n - cutoff if pos is not None else None,
                **excursion,
            )
        )
    return result, group
