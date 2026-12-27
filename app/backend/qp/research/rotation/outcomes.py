"""Forward labels kept separate from the review evidence. No outcome selects a seat."""

from __future__ import annotations

from statistics import fmean

from qp.research.leaders import HOLD
from qp.research.leaders.signals import Event
from qp.research.leaders.tape import Tape
from qp.research.persistence import REVIEW
from qp.research.persistence.outcomes import labels
from qp.research.persistence.signals import Instructions
from qp.research.personal.report import Row
from qp.research.trend.signals import BENCH

from .signals import Ticket, coverage


def future(tape: Tape, code: str, lo: int, hi: int, last: int) -> float | None:
    if hi > last:
        return None
    a, b = (tape.market.bars.get(tape.stocks.dates[i], {}).get(code) for i in (lo, hi))
    if a and b and a.volume > 0 and b.volume > 0:
        return b.adjusted_open / a.adjusted_open - 1
    return None


def score(
    tape: Tape, e: Event, old: Instructions, ticket: Ticket, last: int, admission: str
) -> tuple[list[Row], list[Row], list[Row]]:
    lo, hi = e.t + REVIEW + 1, e.t + HOLD + 1
    marks, panel = labels(tape, e, old, REVIEW, HOLD - REVIEW, last, admission)
    if not marks:
        if ticket.rows:
            raise ValueError("impossible review")
        return [], [], []
    sector = future(tape, e.etf, lo, hi, last)
    market = future(tape, BENCH, lo, hi, last)
    peers = {r["code"]: r["change"] for r in panel if r["code"] not in e.picks["A"]}
    valid = [r for r in peers.values() if r is not None]
    mean = fmean(valid) if len(valid) >= coverage(len(peers)) else None
    close = {r["code"]: r["open1"] for r in panel}
    rows = []
    for r, s in zip(marks, ticket.rows, strict=True):
        code = r["code"]
        if r["forecast"] != s["parent"] or code != s["code"] or len(peers) != s["eligible"]:
            raise ValueError("displaced review")
        target = s["prices"][0] if s["prices"] else None
        finish = close[code]
        ret = r["change"]
        difference = ret - mean if mean is not None and ret is not None else None
        reached = None
        if r["best"] is not None and target is not None:
            reached = any(q.adjusted >= target for i in range(lo, hi) if (q := tape.quote(i, code)) is not None)
        reason = "censored" if hi > last else "missing" if ret is None else "thin" if mean is None else ""
        rows.append(
            dict(
                **{
                    k: r[k]
                    for k in (
                        "event",
                        "group",
                        "admission",
                        "slot",
                        "code",
                        "entry",
                        "asof",
                        "start",
                        "end",
                        "warn",
                        "rank",
                        "top",
                        "bottom",
                        "worst",
                        "best",
                        "severe",
                        "closes",
                    )
                },
                forecast=s["seal"],
                regime=s["regime"],
                pullback=s["pullback"],
                lag=s["lag"],
                ret5=s["ret5"],
                planned="R" in s["orders"],
                reason=reason,
                rank_reason=r["reason"],
                peers=len(valid),
                required=s["needed"],
                change=ret,
                peer_return=mean,
                sector_return=sector,
                market_return=market,
                sector_excess=None if sector is None or market is None else sector - market,
                peer_excess=None if mean is None or market is None else mean - market,
                relative=difference,
                ahead=None if difference is None else difference > 0,
                loss=None if ret is None else ret < 0,
                recovered=None if finish is None or target is None else finish >= target,
                reached=reached,
            )
        )
    return rows, panel, marks
