"""Pair funded retention decisions with ex-post concentration and key-day evidence."""

from __future__ import annotations

from pathlib import Path
from typing import ClassVar

from qp.research import horizon
from qp.research.horizon.signals import freeze as parent_freeze
from qp.research.industry import BANDS, GROUPS
from qp.research.industry.panel import build_panel
from qp.research.industry.signals import observe
from qp.research.leaders.__main__ import cell
from qp.research.leaders.signals import Event, Sample, sample
from qp.research.leaders.tape import Tape
from qp.research.persistence.signals import form as parent_form
from qp.research.personal.ledger import INITIAL, MONTHLY
from qp.research.personal.report import Row
from qp.research.precursor.study import Replay as BaseReplay
from qp.research.precursor.study import Study, identities
from qp.research.return_sources.diagnostics import BLOCK, DRAWS, SEED
from qp.research.rotation import signals as previous
from qp.research.rotation.portfolio import Ledger
from qp.research.trend.signals import digest

from . import BOOKS, CASES, FORMAT, PROTOCOL
from .concentration import measure
from .outcomes import describe, score
from .portfolio import impact, random_control, run
from .signals import freeze

TABLES = (
    "signals",
    "events",
    "forecasts",
    "comparisons",
    "reviews",
    "breadth",
    "diagnostics",
    "robustness",
    "legs",
    "matched",
    "accounts",
    "monthly",
    "daily",
    "trades",
    "issues",
    "holdings",
    "windows",
    "costs",
    "seats",
    "attribution",
    "random",
    "profile",
    "focus",
    "impact",
)
LINKED = ("D", "K", "T", "Q", "S")


class Replay(BaseReplay):
    books: ClassVar[tuple[str, ...]] = BOOKS
    primary = "C"
    labels: dict[str, bool | None]
    control = "K"

    def execute(
        self, lo: int, hi: int, events: list[Event], book: str, case: str, draw: bool, trace: bool
    ) -> tuple[Row, Ledger]:
        return run(self.tape, lo, hi, events, self.ends, self.tickets, book, case, draw=draw, trace=trace)

    def contributions(self, events: list[Event], logs: dict[str, Ledger], stats: dict[str, Row]) -> list[Row]:
        rows = []
        for e in events:
            sums = {b: round(sum(h["net"] for h in j.holdings if h["event"] == e.key), 2) for b, j in logs.items()}
            purchases = [h for h in logs["C"].holdings if h["event"] == e.key]
            due = self.tape.stamp(e.t + 21) if e.t + 21 <= self.band.end else None
            rows.append(
                dict(
                    event=e.key,
                    group=e.group,
                    **sums,
                    total=round(sums["C"] - sums["K"], 2),
                    retained=round(sums["C"] - sums["D"], 2),
                    exit=round(sums["D"] - sums["K"], 2),
                    big=self.labels[e.key],
                    buys=len(purchases),
                    exits=sum(h["closed"] and (due is None or h["through"] < due) for h in purchases),
                )
            )
        return rows


def verdict(z: Row, test: Row, control: Row) -> Row:
    stats = z["stats"]
    spread = z["economics"]["spread"]
    matched = z["equal"]["K"]["matched"]
    profit = stats["C"]["profit"]
    stop = min(profit, spread, matched) <= 0
    return dict(
        status="stop" if stop else "insufficient",
        promotion_allowed=False,
        stop=stop,
        exit=round(stats["D"]["profit"] - stats["K"]["profit"], 2),
        retained=round(stats["C"]["profit"] - stats["D"]["profit"], 2),
        direction=spread,
        matched=matched,
        profit=profit,
        sparse=test["sparse"],
        above_random=profit > control["median"],
        above_simple=all(profit > stats[k]["profit"] for k in ("K", "D", "W", "E")),
        drawdown_flag=stats["C"]["drawdown"] > min(stats["K"]["drawdown"], 0.15),
    )


def analyze(tape: Tape, study: Study, name: str, band: Sample, identity: Row) -> Row:
    if len(band.complete) < 12 or next(iter(band.complete.values()))[0] != band.start:
        raise ValueError("insufficient full months")
    facts, _, prior = parent_form(tape.stocks, band)
    predictions, _, _ = previous.form(tape, band, prior)
    if (
        band.daily[-1]["seal"] != identity["signal_root"]
        or digest(facts) != identity["events"]
        or digest(predictions) != identity["predictions"]
    ):
        raise ValueError("changed parent events or reviews")
    decisions = {r["event"]: r["admission"] for r in facts}
    chosen = [e for e in band.events if decisions[e.key] == "admitted"]
    study.add("signals", band.daily, band=name)
    study.add("events", facts, band=name)
    opportunities = [e for e in band.events if e.picks]
    parents = {}
    for e in opportunities:
        original, observed = parent_freeze(tape, e, decisions[e.key], band.end)
        parents[e.key] = original
        study.add("breadth", observed, band=name)
        study.add("reviews", original["reviews"], band=name, event=e.key)
    if digest(parents) != identity["confirmation"]:
        raise ValueError("changed horizon decisions")
    tickets = {e.key: freeze(tape, e, parents[e.key], band.end) for e in opportunities}
    study.add("forecasts", list(tickets.values()), band=name)
    root = digest(tickets)
    rows = []
    for e in opportunities:
        row, seats = score(tape, e, band.end, tickets[e.key])
        rows.append(row)
        study.add("seats", seats, band=name)
    study.add("comparisons", rows, band=name)
    tests, checks = describe(rows, list(band.complete))
    for scope, test in tests.items():
        study.add("profile", test["profile"], band=name, scope=scope)
        study.add("diagnostics", [dict(scope=scope, **test)], band=name)
    study.add("robustness", checks, band=name)
    runner = Replay(tape, study, name, band, tickets, {hi for _, hi in band.complete.values()})
    runner.labels = {x["event"]: x["big"] for x in rows}
    cases = {case: runner.compare(chosen, case) for case in CASES}
    for case, comparison in cases.items():
        timeline = {
            book: [d for d in study.tables["daily"] if d["band"] == name and d["case"] == case and d["book"] == book]
            for book in BOOKS
        }
        focus = measure(comparison["attribution"], timeline)
        comparison["focus"] = focus
        for k, item in focus.items():
            study.add("focus", [item], band=name, case=case, book=k)
    z = cases["standard"]
    fills = [
        {k: str(cell(v)) for k, v in r.items()}
        for r in study.tables["trades"]
        if r["book"] in LINKED and r["band"] == name and r["case"] == "standard"
    ]
    if (
        digest({k: (z["stats"][k], z["daily"][k]) for k in LINKED}) != identity["accounts"]
        or digest(sorted(fills, key=lambda x: LINKED.index(x["book"]))) != identity["fills"]
    ):
        raise ValueError("parent daily ledger or trades mismatch")
    control, paths = random_control(tape, band.start, band.end, chosen, tickets, z["stats"]["C"]["profit"])
    study.add("random", paths, band=name)
    omitted = impact(tape, band.start, band.end, chosen, tickets, z["focus"])
    for book, simulations in omitted.items():
        study.add("impact", simulations, band=name, book=book)
    if digest(tickets) != root:
        raise ValueError("decision changed after scoring")
    return {
        "from": tape.stamp(band.start),
        "through": tape.stamp(band.end),
        "parent": identity,
        "sessions": len(band.daily),
        "onsets": len(facts),
        "admitted": len(chosen),
        "forecast_root": root,
        "events": rows,
        "impact": omitted,
        "test": tests["admitted"],
        "all_test": tests["all"],
        "robustness": checks,
        "cases": cases,
        "random": control,
        "verdict": verdict(z, tests["admitted"], control),
    }


def build(tape: Tape, source: Row, signal_root: str, parent: Path, parent_pin: str, trades_pin: str) -> Study:
    upstream = {
        **source,
        "execution_digest": tape.pin,
        "industry_root": signal_root,
    }
    anchors = identities(parent, parent_pin, upstream, trades_pin, horizon.FORMAT, horizon.PROTOCOL, LINKED)
    panel = build_panel(tape.stocks)
    observations = observe(tape.market, panel)
    if observations[-1].record["seal"] != signal_root:
        raise ValueError("changed industry signal chain")
    bands = {name: sample(tape, panel, observations, bounds) for name, bounds in BANDS.items()}
    del panel, observations
    study = Study(
        dict(
            format=FORMAT,
            protocol=PROTOCOL,
            source={
                **upstream,
                "horizon_digest": parent_pin,
                "horizon_protocol": horizon.PROTOCOL,
                "trades_digest": trades_pin,
            },
            books=BOOKS,
            groups=GROUPS,
            initial=INITIAL,
            withdrawal=MONTHLY,
            seed=SEED,
            block=BLOCK,
            draws=DRAWS,
            historical=True,
            forward_samples=0,
            actual_expenses=False,
            promotion_allowed=False,
        ),
        tables={k: [] for k in TABLES},
    )
    r = study.report
    r["bands"] = {name: analyze(tape, study, name, band, anchors[name]) for name, band in bands.items()}
    r["table_roots"] = {key: digest(rows) for key, rows in study.tables.items()}
    r["verdict"] = dict(r["bands"]["recent"]["verdict"], early_direction=r["bands"]["early"]["verdict"]["direction"])
    return study
