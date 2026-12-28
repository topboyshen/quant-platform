"""Signed cash attribution. Avoid using a small or negative total as a share denominator."""

from __future__ import annotations

from math import fsum

from qp.research.persistence.attribution import cents
from qp.research.personal.report import Row

from . import BOOKS


def concentration(amounts: dict[str, int]) -> Row:
    winners = sorted(((k, v) for k, v in amounts.items() if v > 0), key=lambda x: (-x[1], x[0]))
    positive = sum(v for _, v in winners)
    net = sum(amounts.values())
    hhi = fsum((v / positive) ** 2 for _, v in winners)
    top = {f"top{k}": sum(v for _, v in winners[:k]) / 100 for k in (1, 3, 5)}
    return dict(
        n=len(amounts),
        winners=len(winners),
        positive=positive / 100,
        negative=(net - positive) / 100,
        net=net / 100,
        **top,
        share=cents(top["top3"]) / positive if positive else None,
        hhi=hhi or None,
        effective=1 / hhi if hhi else None,
        without=(net - cents(top["top3"])) / 100,
        leaders=[dict(key=k, net=v / 100) for k, v in winners[:5]],
    )


def measure(rows: list[Row], daily: dict[str, list[Row]]) -> Row:
    def net(ledger: str, big: bool | None) -> int:
        return sum(cents(r[ledger]) for r in rows if r["big"] is big)

    base = net("K", True)
    changes = {b: {d["day"]: cents(d["nav"]) - cents(d["opening"]) for d in daily[b]} for b in BOOKS}
    dates = [v["key"] for v in concentration(changes["K"])["leaders"][:3]]
    result = {}
    for book in BOOKS:
        events = concentration({r["event"]: cents(r[book]) for r in rows})
        days = concentration(changes[book])
        if events["net"] != days["net"] or len(rows) != events["n"] or len(daily[book]) != days["n"]:
            raise ValueError("unreconciled calendar and events")
        big = net(book, True)
        result[book] = dict(
            events=events,
            days=days,
            big_net=big / 100,
            other_net=net(book, False) / 100,
            unknown_net=net(book, None) / 100,
            capture=big / base if base > 0 else None,
            kept=sum(r["big"] is True and r[book] > 0 for r in rows),
            missed=sum(changes[book][d] for d in dates) / 100,
        )
    return result
