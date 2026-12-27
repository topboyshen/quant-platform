"""Rebuild the parent plan, seal the forecasts, then score and fund them on two disjoint clocks."""

from __future__ import annotations

import gzip
import hashlib
import io
import json
from dataclasses import dataclass, field
from pathlib import Path
from statistics import median

from qp.research import leaders
from qp.research.full_cost.economics import amounts
from qp.research.industry import BANDS, GROUPS
from qp.research.industry.panel import build_panel
from qp.research.industry.signals import observe
from qp.research.leaders.account import Journal
from qp.research.leaders.inference import bridge, costs
from qp.research.leaders.signals import Event, Sample, allocate, sample
from qp.research.leaders.tape import Tape
from qp.research.personal.ledger import INITIAL, MONTHLY
from qp.research.personal.report import Row
from qp.research.return_sources.diagnostics import BLOCK, DRAWS, SEED
from qp.research.trend.signals import digest

from . import BOOKS, CASES, FORMAT, HORIZONS, PROTOCOL
from .attribution import ledger_rows, reconcile, verdict
from .diagnostics import describe
from .outcomes import labels
from .portfolio import random_control, run
from .signals import Instructions, form

TABLES = (
    "signals",
    "events",
    "forecasts",
    "outcomes",
    "universe",
    "diagnostics",
    "grades",
    "transitions",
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
)
LINKED = ("A", "M", "F")


@dataclass
class Study:
    report: Row
    tables: dict[str, list[Row]] = field(default_factory=lambda: {k: [] for k in TABLES})

    def add(self, name: str, rows: list[Row], **keys: str) -> None:
        self.tables[name].extend({**keys, **row} for row in rows)


def parent_identity(path: Path, pin: str, source: Row) -> dict[str, Row]:
    """Discard the old report. Only identity checks, never labels, leave this function."""
    if path.is_symlink() or not path.is_file() or not 0 < path.stat().st_size <= 32_000_000:
        raise ValueError("unsafe parent report")
    content = path.read_bytes()
    if hashlib.sha256(content).hexdigest() != pin:
        raise ValueError("changed parent")
    with gzip.open(io.BytesIO(content), "rb") as file:
        raw = file.read(64_000_001)
    if len(raw) > 64_000_000:
        raise ValueError("oversized or changed parent")
    r = json.loads(raw)
    if (
        r["format"] != leaders.FORMAT
        or r["protocol"] != leaders.PROTOCOL
        or r["source"] != source
        or r["historical"] is not True
        or r["promotion_allowed"] is not False
        or r["forward_samples"] != 0
        or set(r["bands"]) != set(BANDS)
    ):
        raise ValueError("incompatible upstream study")
    identities = {}
    for name, b in r["bands"].items():
        z = b["cases"]["standard"]
        identities[name] = dict(
            signal_root=b["signal_root"],
            events=digest(b["events"]),
            accounts=digest({k: (z["stats"][k], z["daily"][k]) for k in LINKED}),
        )
    return identities


@dataclass
class Replay:
    tape: Tape
    study: Study
    name: str
    band: Sample
    tickets: dict[str, Instructions]
    outcomes: list[Row]
    ends: set[int]

    def accounts(
        self, case: str, start: str, lo: int, hi: int, events: list[Event], draw: bool
    ) -> tuple[dict[str, Row], dict[str, Journal]]:
        full = start == "full" and not draw
        stats = {}
        logs = {}
        for book in BOOKS:
            state, journal = run(self.tape, lo, hi, events, self.ends, self.tickets, book, case, draw=draw, trace=full)
            stats[book] = state
            logs[book] = journal
            label = dict(band=self.name, case=case, book=book)
            flow = dict(start=start, flow="draw" if draw else "hold")
            self.study.add("accounts", [state], **label, **flow)
            self.study.add("monthly", journal.months, **label, **flow)
            if full:
                for table in ("daily", "trades", "issues", "holdings"):
                    self.study.add(table, getattr(journal, table), **label)
        return stats, logs

    def rolling(self, case: str) -> list[Row]:
        calendar = list(self.band.complete.items())
        result = []
        for i in range(len(calendar) - 11):
            start, (lo, _) = calendar[i]
            hi = calendar[i + 11][1][1]
            choices = allocate(self.band.events, lo, hi)
            events = [e for e in self.band.events if choices.get(e.key) == "admitted"]
            stats, logs = self.accounts(case, start, lo, hi, events, False)
            draw, _ = self.accounts(case, start, lo, hi, events, True)
            econ = amounts(bridge(logs["P"].months, logs["A"].months))
            row: Row = dict(start=start, through=self.tape.stamp(hi), admitted=[e.key for e in events], **econ)
            for b in BOOKS:
                for k in ("profit", "drawdown", "blocked", "retries"):
                    row[b + "_" + k] = stats[b][k]
                for k in ("paid", "gap", "nav"):
                    row[b + "_" + k] = draw[b][k]
            result.append(row)
        self.study.add("windows", result, band=self.name, case=case)
        return result

    def compare(self, events: list[Event], case: str) -> Row:
        stats, logs = self.accounts(case, "full", self.band.start, self.band.end, events, False)
        months = bridge(logs["P"].months, logs["A"].months)
        windows = self.rolling(case)
        econ, charges = costs(months, windows)
        payouts = {
            b: dict(
                full=sum(x[b + "_gap"] == 0 for x in windows),
                median_gap=median(x[b + "_gap"] for x in windows),
                preserve=sum(x[b + "_gap"] == 0 and x[b + "_nav"] >= INITIAL for x in windows),
            )
            for b in BOOKS
        }
        seats = ledger_rows(events, self.outcomes, logs)
        attribution, impact, split = reconcile(seats, stats)
        for name, rows in (("seats", seats), ("attribution", attribution), ("costs", charges)):
            self.study.add(name, rows, band=self.name, case=case)
        detailed = case == "standard"
        return dict(
            stats=stats,
            months=months,
            windows=windows,
            economics=econ,
            costs=charges,
            payouts=payouts,
            impact=impact,
            split=split,
            attribution=attribution if detailed else [],
            seats=seats if detailed else [],
            daily={k: j.daily for k, j in logs.items()} if detailed else {},
        )


def analyze(tape: Tape, study: Study, name: str, band: Sample, identity: Row) -> Row:
    if len(band.complete) < 12 or next(iter(band.complete.values()))[0] != band.start:
        raise ValueError("insufficient full months")
    facts, predictions, tickets = form(tape.stocks, band)
    if band.daily[-1]["seal"] != identity["signal_root"] or digest(facts) != identity["events"]:
        raise ValueError("different source times or rosters")
    study.add("signals", band.daily, band=name)
    study.add("events", facts, band=name)
    study.add("forecasts", predictions, band=name)
    decisions = {r["event"]: r["admission"] for r in facts}
    chosen = [e for e in band.events if decisions[e.key] == "admitted"]
    outcomes = []
    for e in band.events:
        if not e.picks:
            continue
        for offset, horizon in HORIZONS:
            marks, all_peers = labels(tape, e, tickets[e.key], offset, horizon, band.end, decisions[e.key])
            study.add("universe", all_peers, band=name)
            outcomes.extend(marks)
    checks, grades, changes = describe(outcomes, list(band.complete))
    for key, table in (("outcomes", outcomes), ("diagnostics", checks), ("grades", grades), ("transitions", changes)):
        study.add(key, table, band=name)
    runner = Replay(tape, study, name, band, tickets, outcomes, {hi for _, hi in band.complete.values()})
    cases = {case: runner.compare(chosen, case) for case in CASES}
    z = cases["standard"]
    if digest({k: (z["stats"][k], z["daily"][k]) for k in LINKED}) != identity["accounts"]:
        raise ValueError("parent account mismatch")
    controls = {}
    for book in ("P", "D"):
        summary, paths = random_control(tape, band.start, band.end, chosen, tickets, book, z["stats"][book]["profit"])
        study.add("random", paths, band=name)
        controls[book] = summary
    main = next(x for x in checks if x["scope"] == "admitted" and x["horizon"] == 20)
    return {
        "from": tape.stamp(band.start),
        "through": tape.stamp(band.end),
        "parent": identity,
        "sessions": len(band.daily),
        "onsets": len(facts),
        "admitted": len(chosen),
        "forecast_root": predictions[-1]["seal"] if predictions else None,
        "events": facts,
        "forecasts": predictions,
        "outcomes": outcomes,
        "diagnostics": checks,
        "grades": grades,
        "transitions": changes,
        "cases": cases,
        "controls": controls,
        "verdict": verdict(cases, main, controls["P"]),
    }


def build(tape: Tape, source: Row, signal_root: str, parent: Path, parent_pin: str) -> Study:
    upstream = {**source, "execution_digest": tape.pin, "industry_root": signal_root}
    anchors = parent_identity(parent, parent_pin, upstream)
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
            source={**upstream, "leaders_digest": parent_pin, "leaders_protocol": leaders.PROTOCOL},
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
        )
    )
    r = study.report
    r["bands"] = {name: analyze(tape, study, name, band, anchors[name]) for name, band in bands.items()}
    r["verdict"] = dict(
        **r["bands"]["recent"]["verdict"],
        same_direction=(r["bands"]["recent"]["cases"]["standard"]["economics"]["spread"] > 0)
        == (r["bands"]["early"]["cases"]["standard"]["economics"]["spread"] > 0),
    )
    return study
