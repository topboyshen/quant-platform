"""Independent full and rolling books with three prespecified cash-flow references."""

from __future__ import annotations

from dataclasses import dataclass
from statistics import median
from typing import ClassVar

from qp.research.full_cost.economics import amounts, scenario
from qp.research.leaders.inference import bridge, costs
from qp.research.leaders.signals import Event
from qp.research.patience.diagnostics import efficiency
from qp.research.personal.ledger import INITIAL
from qp.research.personal.report import Row
from qp.research.precursor.study import Replay as BaseReplay
from qp.research.rotation.exposure import explain, legs, match
from qp.research.rotation.portfolio import Ledger

from . import BOOKS, LINKED
from .diagnostics import attribution, capacity
from .portfolio import run


def charges_for(months: list[Row], windows: list[Row], matched: float) -> Row:
    economics, charges = costs(months, windows)
    for item in charges:
        outcomes = [scenario(x, item["monthly"], item["upfront"]) for x in windows]
        separate = [x for x, w in zip(outcomes, windows, strict=True) if w["standalone"]]
        item.update(
            matched_edge=matched - item["future"],
            solo_wins=sum(x["edge"] > 0 for x in separate),
            solo_total=len(separate),
            both_wins=sum(x["both"] for x in outcomes),
        )
    return dict(months=months, economics=economics, costs=charges, windows=windows)


def payout(windows: list[Row], key: str) -> Row:
    return dict(
        full=sum(w[key + "_gap"] == 0 for w in windows),
        median_gap=median(w[key + "_gap"] for w in windows),
        preserve=sum(w[key + "_gap"] == 0 and w[key + "_nav"] >= INITIAL for w in windows),
    )


@dataclass
class Replay(BaseReplay):
    offers: dict[str, Row]
    books: ClassVar[tuple[str, ...]] = BOOKS
    primary = "C"
    control = "R"

    def execute(
        self, lo: int, hi: int, events: list[Event], book: str, case: str, draw: bool, trace: bool
    ) -> tuple[Row, Ledger]:
        shadow = None
        if book == "P":
            # The reference starts flat at the very same boundary and follows the same withdrawals.
            _, reference = run(self.tape, lo, hi, events, self.ends, self.tickets, self.offers, "R", case, draw=draw)
            shadow = reference.calendar
        return run(
            self.tape,
            lo,
            hi,
            events,
            self.ends,
            self.tickets,
            self.offers,
            book,
            case,
            trace=trace,
            draw=draw,
            shadow=shadow,
        )

    def annual(self, case: str) -> tuple[list[Row], dict[str, list[Row]]]:
        calendar = list(self.band.complete.items())
        windows = []
        paired: dict[str, list[Row]] = {k: [] for k in LINKED}
        for n in range(len(calendar) - 11):
            start, (lo, _) = calendar[n]
            hi = calendar[n + 11][1][1]
            events = [e for e in self.band.events if lo <= e.t + 1 <= hi]
            states, logs = self.accounts(case, start, lo, hi, events, False)
            payouts, _ = self.accounts(case, start, lo, hi, events, True)
            for k in LINKED:
                economic = amounts(bridge(logs["C"].months, logs[k].months))
                paired[k].append(dict(start=start, through=self.tape.stamp(hi), standalone=n % 12 == 0, **economic))
            row = dict(paired["R"][-1])
            for b in BOOKS:
                for field in ("profit", "drawdown", "blocked", "retries"):
                    row[b + "_" + field] = states[b][field]
                for field in ("paid", "gap", "nav"):
                    row[b + "_" + field] = payouts[b][field]
            windows.append(row)
        self.study.add("windows", windows, band=self.name, case=case)
        return windows, paired

    def compare(self, events: list[Event], case: str) -> Row:
        stats, logs = self.accounts(case, "full", self.band.start, self.band.end, events, False)
        windows, annual = self.annual(case)
        segments = {k: legs(log) for k, log in logs.items()}
        equal = {}
        costs_by_book = {}
        for b in BOOKS:
            self.study.add("legs", segments[b], band=self.name, case=case, book=b)
            if b == "C":
                continue
            pairs = [match(x, y) for x, y in zip(segments["C"], segments[b], strict=True)]
            self.study.add("matched", pairs, band=self.name, case=case, book=b)
            equal[b] = explain(pairs, list(self.band.complete), intervals=b in LINKED)
            if b in LINKED:
                funding = bridge(logs["C"].months, logs[b].months)
                item = charges_for(funding, annual[b], equal[b]["matched"])
                costs_by_book[b] = item
                self.study.add("benchmarks", annual[b], band=self.name, case=case, against=b)
                self.study.add("costs", item["costs"], band=self.name, case=case, reference=b)
        rows = attribution(events, logs, stats)
        self.study.add(
            "attribution", [{k: v for k, v in r.items() if k != "choices"} for r in rows], band=self.name, case=case
        )
        for r in rows:
            for book in BOOKS:
                self.study.add(
                    "decisions",
                    [r["choices"][book]],
                    band=self.name,
                    case=case,
                    book=book,
                    event=r["event"],
                    group=r["group"],
                )
        cap = capacity(rows, {k: v["entry"] for k, v in self.offers.items()})
        main = costs_by_book["R"]
        return dict(
            stats=stats,
            windows=windows,
            months=main["months"],
            economics=main["economics"],
            costs=main["costs"],
            payouts={k: payout(windows, k) for k in BOOKS},
            benchmarks=costs_by_book,
            equal=equal,
            capacity=cap,
            efficiency={k: efficiency(v) for k, v in segments.items()},
            attribution=rows,
            daily={k: j.daily for k, j in logs.items()} if case == "standard" else {},
        )
