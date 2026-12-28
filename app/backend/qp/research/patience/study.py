"""Rebuild both historical decisions and evaluate a fixed time stop with and without new admissions."""

from __future__ import annotations

import gzip
import hashlib
import json
from pathlib import Path
from typing import ClassVar

from qp.research import rebound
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
from qp.research.rebound.signals import confirm, freeze, openings
from qp.research.return_sources.diagnostics import BLOCK, DRAWS, SEED
from qp.research.rotation import signals as previous
from qp.research.rotation.exposure import explain, match
from qp.research.rotation.portfolio import Ledger
from qp.research.trend.signals import digest

from . import BOOKS, CASES, FORMAT, PROTOCOL
from .diagnostics import attribute, capacity, efficiency, influence, omissions, timing, verdict
from .outcomes import describe, score
from .portfolio import random_control, run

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
    "grid",
    "locked",
    "omissions",
    "influence",
)
LINKED = ("B", "K", "L", "A")


class Replay(BaseReplay):
    books: ClassVar[tuple[str, ...]] = BOOKS
    primary = "R"
    control = "K"
    later: dict[str, Row]

    def execute(
        self, lo: int, hi: int, events: list[Event], book: str, case: str, draw: bool, trace: bool
    ) -> tuple[Row, Ledger]:
        # A rolling window begins flat. Early exits change the future admission stream.
        universe = [e for e in self.band.events if lo <= e.t + 1 <= hi]
        return run(
            self.tape,
            lo,
            hi,
            universe,
            self.ends,
            self.tickets,
            book,
            case,
            draw=draw,
            trace=trace,
            later=self.later if book in ("S", "A") else None,
        )

    def contributions(self, events: list[Event], logs: dict[str, Ledger], stats: dict[str, Row]) -> list[Row]:
        return attribute(
            [e for e in self.band.events if e.picks],
            logs,
            stats,
            [r["execution"] for r in self.band.daily],
            self.band.start,
        )

    def supplement(self, values: dict[str, list[Row]], case: str) -> Row:
        locked = [match(a, b) for a, b in zip(values["W"], values["K"], strict=True)]
        self.study.add("locked", locked, band=self.name, case=case)
        return dict(
            locked=explain(locked, list(self.band.complete), intervals=True),
            efficiency={k: efficiency(v) for k, v in values.items()},
        )


def anchors_for(path: Path, pin: str, source: Row, trades_pin: str) -> dict[str, Row]:
    # Only commitments may cross the boundary. Never read old decisions as inputs.
    anchors = identities(path, pin, source, trades_pin, rebound.FORMAT, rebound.PROTOCOL, LINKED)
    content = path.read_bytes()
    if hashlib.sha256(content).hexdigest() != pin:
        raise ValueError("parent changed during read")
    data = json.loads(gzip.decompress(content))
    for k, value in anchors.items():
        value["second"] = data["bands"][k]["confirmation_root"]
    return anchors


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
    if root != identity["confirmation"] or late_root != identity["second"]:
        raise ValueError("changed historical decision prefixes")
    rows = []
    for e in opportunities:
        seats = openings(tape, e, band.end, 21)
        ticket = tickets[e.key]
        dates = [tape.stamp(i) if i <= band.end else None for i in range(e.t + 1, e.t + 22)]
        rows.append(score(ticket, later[e.key], seats, dates))
        study.add("seats", seats, band=name)
    study.add("comparisons", rows, band=name)
    tests, checks = describe(rows, list(band.complete))
    for scope, test in tests.items():
        study.add("profile", test["profile"], band=name, scope=scope)
        study.add("diagnostics", [dict(scope=scope, **test)], band=name)
    study.add("robustness", checks, band=name)
    runner = Replay(tape, study, name, band, tickets, {hi for _, hi in band.complete.values()})
    runner.later = later
    cases = {case: runner.compare(chosen, case) for case in CASES}
    for comparison in cases.values():
        comparison["capacity"] = capacity(comparison["attribution"])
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
    control, paths = random_control(tape, band.start, band.end, band.events, tickets, z["stats"]["R"]["profit"])
    study.add("random", paths, band=name)
    changes = influence(tape, band, tickets, z, rows)
    grid = timing(tape, band, tickets, cases)
    dropped = omissions(tape, band, tickets, rows)
    study.add("grid", grid, band=name)
    study.add("omissions", dropped, band=name)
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
        "grid": grid,
        "omissions": dropped,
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
    anchors = anchors_for(parent, parent_pin, upstream, trades_pin)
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
                "rebound_digest": parent_pin,
                "rebound_protocol": rebound.PROTOCOL,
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
