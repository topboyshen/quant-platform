"""Compare the cost of abandoning laggards with the benefit of waiting for a second leg."""

from __future__ import annotations

from pathlib import Path
from typing import ClassVar

from qp.research import capture
from qp.research.capture.portfolio import run as reference
from qp.research.capture.signals import freeze as retain
from qp.research.horizon.signals import freeze as parent_freeze
from qp.research.industry import BANDS, GROUPS
from qp.research.industry.panel import build_panel
from qp.research.industry.signals import observe
from qp.research.leaders.__main__ import cell
from qp.research.leaders.signals import Event, Sample, sample
from qp.research.leaders.tape import Tape
from qp.research.persistence.attribution import cents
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
from .outcomes import describe, reveal
from .portfolio import influence, random_control, run
from .signals import confirm, freeze, openings

TABLES = (
    "signals",
    "events",
    "forecasts",
    "comparisons",
    "confirmations",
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
    "breakdown",
    "influence",
)
LINKED = ("C", "K", "T", "Q")


class Replay(BaseReplay):
    books: ClassVar[tuple[str, ...]] = BOOKS
    primary = "B"
    later: dict[str, Row]
    references: dict[str, Row]
    labels: dict[str, bool | None]
    control = "K"

    def execute(
        self, lo: int, hi: int, events: list[Event], book: str, case: str, draw: bool, trace: bool
    ) -> tuple[Row, Ledger]:
        if book in LINKED:
            prior_case = "standard" if case in ("adverse", "delay") else case
            return reference(
                self.tape, lo, hi, events, self.ends, self.references, book, prior_case, draw=draw, trace=trace
            )
        return run(
            self.tape,
            lo,
            hi,
            events,
            self.ends,
            self.tickets,
            book,
            case,
            draw=draw,
            trace=trace,
            later=self.later if book in ("A", "F") else None,
        )

    def contributions(self, events: list[Event], logs: dict[str, Ledger], stats: dict[str, Row]) -> list[Row]:
        rows = []
        for e in events:
            sums = {b: sum(cents(h["net"]) for h in j.holdings if h["event"] == e.key) / 100 for b, j in logs.items()}
            purchases = [h for h in logs["B"].holdings if h["event"] == e.key]
            due = self.tape.stamp(e.t + 21) if e.t + 21 <= self.band.end else None
            rows.append(
                dict(
                    event=e.key,
                    group=e.group,
                    **sums,
                    state=self.tickets[e.key]["state"],
                    total=round(sums["B"] - sums["K"], 2),
                    wait=round(sums["B"] - sums["L"], 2),
                    exit=round(sums["L"] - sums["K"], 2),
                    big=self.labels[e.key],
                    buys=len(purchases),
                    exits=sum(h["closed"] and (due is None or h["through"] < due) for h in purchases),
                )
            )
        return rows


def breakdown(rows: list[Row]) -> list[Row]:
    result = []
    for state in ("coil", "weak", "clear", "unknown"):
        for label in (True, False, None):
            pool = [r for r in rows if r["state"] == state and r["big"] is label]
            result.append(
                dict(
                    state=state,
                    big=label,
                    n=len(pool),
                    **{k: sum(cents(r[k]) for r in pool) / 100 for k in (*BOOKS, "total", "wait", "exit")},
                )
            )
    return result


def verdict(z: Row, test: Row, control: Row) -> Row:
    stats = z["stats"]
    spread = z["economics"]["spread"]
    matched = z["equal"]["K"]["matched"]
    profit = stats["B"]["profit"]
    stop = min(profit, spread, matched) <= 0
    return dict(
        status="stop" if stop else "insufficient",
        promotion_allowed=False,
        stop=stop,
        exit=round(stats["L"]["profit"] - stats["K"]["profit"], 2),
        wait=round(stats["B"]["profit"] - stats["L"]["profit"], 2),
        direction=spread,
        matched=matched,
        profit=profit,
        sparse=test["sparse"],
        above_random=profit > control["median"],
        above_simple=all(profit > stats[k]["profit"] for k in ("K", "L", "I")),
        positive_screen=all(test[k] is not None and test[k] > 0 for k in ("lift", "edge")),
        drawdown_flag=stats["B"]["drawdown"] > min(stats["K"]["drawdown"], 0.15),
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
    tickets = {}
    for e in opportunities:
        ticket, peers = freeze(tape, e, decisions[e.key], band.end)
        tickets[e.key] = ticket
        study.add("breadth", peers, band=name)
    root = digest(tickets)
    study.add("forecasts", list(tickets.values()), band=name)
    later = {e.key: confirm(tape, e, tickets[e.key], band.end) for e in opportunities}
    late_root = digest(later)
    study.add("confirmations", list(later.values()), band=name)
    original = {}
    for e in opportunities:
        prior_ticket, _ = parent_freeze(tape, e, decisions[e.key], band.end)
        original[e.key] = retain(tape, e, prior_ticket, band.end)
    if digest(original) != identity["confirmation"]:
        raise ValueError("changed capture decisions")
    rows = []
    for e in opportunities:
        seats = openings(tape, e, band.end, 21)
        ticket = tickets[e.key]
        dates = [tape.stamp(i) if i <= band.end else None for i in range(e.t + 1, e.t + 22)]
        rows.append(dict(ticket, later=later[e.key], dates=dates, **reveal(ticket, seats)))
        study.add("seats", seats, band=name)
    study.add("comparisons", rows, band=name)
    tests, checks = describe(rows, list(band.complete))
    for scope, test in tests.items():
        study.add("profile", test["profile"], band=name, scope=scope)
        study.add("diagnostics", [dict(scope=scope, **test)], band=name)
    study.add("robustness", checks, band=name)
    runner = Replay(tape, study, name, band, tickets, {hi for _, hi in band.complete.values()})
    runner.later = later
    runner.references = original
    runner.labels = {x["event"]: x["big"] for x in rows}
    cases = {case: runner.compare(chosen, case) for case in CASES}
    for case, comparison in cases.items():
        split = breakdown(comparison["attribution"])
        comparison["breakdown"] = split
        study.add("breakdown", split, band=name, case=case)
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
    control, paths = random_control(tape, band.start, band.end, chosen, tickets, z["stats"]["B"]["profit"])
    study.add("random", paths, band=name)
    changes = influence(tape, band.start, band.end, chosen, tickets, z)
    study.add("influence", changes, band=name)
    if digest(tickets) != root or digest(later) != late_root:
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
        "influence": changes,
        "confirmation_root": late_root,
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
    anchors = identities(parent, parent_pin, upstream, trades_pin, capture.FORMAT, capture.PROTOCOL, LINKED)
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
                "capture_digest": parent_pin,
                "capture_protocol": capture.PROTOCOL,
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
