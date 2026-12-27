"""Rebuild the parent plan, seal the forecasts, then score and fund them on two disjoint clocks."""

from __future__ import annotations

import csv
import gzip
import hashlib
import io
import json
from dataclasses import dataclass, field
from pathlib import Path
from statistics import median

from qp.research import leaders, persistence
from qp.research.full_cost.economics import amounts
from qp.research.industry import BANDS, GROUPS
from qp.research.industry.panel import build_panel
from qp.research.industry.signals import observe
from qp.research.leaders.__main__ import cell
from qp.research.leaders.inference import bridge, costs
from qp.research.leaders.signals import Event, Sample, allocate, sample
from qp.research.leaders.tape import Tape
from qp.research.persistence import REVIEW
from qp.research.persistence.signals import form as parent_form
from qp.research.personal.ledger import INITIAL, MONTHLY
from qp.research.personal.report import Row
from qp.research.return_sources.diagnostics import BLOCK, DRAWS, SEED
from qp.research.trend.signals import digest

from . import BOOKS, CASES, CONTROLS, FORMAT, PROTOCOL
from .attribution import reconcile, seats, verdict
from .diagnostics import describe
from .exposure import compare as equalize
from .outcomes import score
from .portfolio import Ledger, random_control, run
from .signals import Ticket, form

TABLES = (
    "signals",
    "events",
    "forecasts",
    "outcomes",
    "universe",
    "diagnostics",
    "breadth",
    "robustness",
    "event_outcomes",
    "reviews",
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
)
LINKED = ("A", "D", "E", "F")


@dataclass
class Study:
    report: Row
    tables: dict[str, list[Row]] = field(default_factory=lambda: {k: [] for k in TABLES})

    def add(self, name: str, rows: list[Row], **keys: str) -> None:
        self.tables[name].extend({**keys, **row} for row in rows)


def parent_identity(path: Path, pin: str, source: Row, trades_pin: str) -> dict[str, Row]:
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
        r["format"] != persistence.FORMAT
        or r["protocol"] != persistence.PROTOCOL
        or r["source"] != source
        or r["historical"] is not True
        or r["promotion_allowed"] is not False
        or r["forward_samples"] != 0
        or set(r["bands"]) != set(BANDS)
    ):
        raise ValueError("incompatible upstream study")
    trades = path.with_name("trades.csv")
    if trades.is_symlink() or not trades.is_file() or not 0 < trades.stat().st_size <= 32_000_000:
        raise ValueError("unsafe trade archive")
    data = trades.read_bytes()
    if hashlib.sha256(data).hexdigest() != trades_pin:
        raise ValueError("changed trade archive")
    archived = list(csv.DictReader(io.StringIO(data.decode("utf-8-sig"))))
    identities = {}
    for name, b in r["bands"].items():
        z = b["cases"]["standard"]
        identities[name] = dict(
            signal_root=b["parent"]["signal_root"],
            predictions=digest(b["forecasts"]),
            reviews=digest([x for x in b["outcomes"] if x["offset"] == REVIEW]),
            fills=digest(
                [r for r in archived if r["band"] == name and r["case"] == "standard" and r["book"] in LINKED]
            ),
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
    tickets: dict[str, Ticket]
    ends: set[int]

    def accounts(
        self, case: str, start: str, lo: int, hi: int, events: list[Event], draw: bool
    ) -> tuple[dict[str, Row], dict[str, Ledger]]:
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
            econ = amounts(bridge(logs["R"].months, logs["A"].months))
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
        months = bridge(logs["R"].months, logs["A"].months)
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
        seat_rows = seats(self.tape, events, self.band.end, self.tickets, logs, case)
        split, attribution, impact = reconcile(seat_rows, stats)
        equal, legs, matched = equalize(logs, list(self.band.complete))
        for name, rows in (
            ("seats", seat_rows),
            ("attribution", attribution),
            ("costs", charges),
            ("legs", legs),
            ("matched", matched),
        ):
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
            seats=seat_rows if detailed else [],
            equal=equal,
            daily={k: j.daily for k, j in logs.items()} if detailed else {},
        )


def analyze(tape: Tape, study: Study, name: str, band: Sample, identity: Row) -> Row:
    if len(band.complete) < 12 or next(iter(band.complete.values()))[0] != band.start:
        raise ValueError("insufficient full months")
    facts, forecasts, prior = parent_form(tape.stocks, band)
    if (
        band.daily[-1]["seal"] != identity["signal_root"]
        or digest(facts) != identity["events"]
        or digest(forecasts) != identity["predictions"]
    ):
        raise ValueError("shifted parent dates, seats or forecasts")
    predictions, breadth, tickets = form(tape, band, prior)
    decisions = {r["event"]: r["admission"] for r in facts}
    chosen = [e for e in band.events if decisions[e.key] == "admitted"]
    outcomes = []
    old = []
    reviews = []
    for e in band.events:
        if not e.picks:
            continue
        ticket = tickets[e.key]
        reviews.append(
            dict(
                event=e.key,
                admission=decisions[e.key],
                signal=tape.stamp(e.t),
                review=ticket.rows[0]["asof"] if ticket.rows else None,
                status="observed" if ticket.rows else "censored",
                regime=ticket.rows[0]["regime"] if ticket.rows else None,
                exits=len(ticket.exit("R")),
            )
        )
        marks, peers, prior_marks = score(tape, e, prior[e.key], ticket, band.end, decisions[e.key])
        study.add("universe", peers, band=name)
        old.extend(prior_marks)
        outcomes.extend(marks)
    if digest(old) != identity["reviews"]:
        raise ValueError("displaced forward outcomes")
    tests, checks, robustness, cells = describe(outcomes, list(band.complete))
    for key, table in (
        ("signals", band.daily),
        ("events", facts),
        ("forecasts", predictions),
        ("breadth", breadth),
        ("reviews", reviews),
        ("outcomes", outcomes),
        ("diagnostics", checks),
        ("robustness", robustness),
        ("event_outcomes", cells),
    ):
        study.add(key, table, band=name)
    runner = Replay(tape, study, name, band, tickets, {hi for _, hi in band.complete.values()})
    cases = {case: runner.compare(chosen, case) for case in CASES}
    z = cases["standard"]
    fills = [
        {k: str(cell(v)) for k, v in r.items()}
        for r in study.tables["trades"]
        if r["book"] in LINKED and r["band"] == name and r["case"] == "standard"
    ]
    if (
        digest({k: (z["stats"][k], z["daily"][k]) for k in LINKED}) != identity["accounts"]
        or digest(fills) != identity["fills"]
    ):
        raise ValueError("parent daily ledger or trades mismatch")
    controls = {}
    for control in CONTROLS:
        result, paths = random_control(tape, band.start, band.end, chosen, tickets, control, z["stats"]["R"]["profit"])
        study.add("random", paths, band=name)
        controls[control] = result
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
        "tests": tests,
        "robustness": robustness,
        "event_outcomes": cells,
        "reviews": reviews,
        "cases": cases,
        "controls": controls,
        "verdict": verdict(cases, tests["admitted"], controls),
    }


def build(
    tape: Tape, source: Row, signal_root: str, parent: Path, parent_pin: str, leaders_pin: str, trades_pin: str
) -> Study:
    upstream = {
        **source,
        "execution_digest": tape.pin,
        "industry_root": signal_root,
        "leaders_digest": leaders_pin,
        "leaders_protocol": leaders.PROTOCOL,
    }
    anchors = parent_identity(parent, parent_pin, upstream, trades_pin)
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
                "persistence_digest": parent_pin,
                "persistence_protocol": persistence.PROTOCOL,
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
        )
    )
    r = study.report
    r["bands"] = {name: analyze(tape, study, name, band, anchors[name]) for name, band in bands.items()}
    r["table_roots"] = {key: digest(rows) for key, rows in study.tables.items()}
    r["verdict"] = decision(r["bands"])
    return study


def decision(bands: dict[str, Row]) -> Row:
    return dict(
        **bands["recent"]["verdict"],
        same_direction=(bands["recent"]["cases"]["standard"]["economics"]["spread"] > 0)
        == (bands["early"]["cases"]["standard"]["economics"]["spread"] > 0),
        same_matched_direction=(bands["recent"]["cases"]["standard"]["equal"]["R"]["matched"] > 0)
        == (bands["early"]["cases"]["standard"]["equal"]["R"]["matched"] > 0),
        early_direction=bands["early"]["verdict"]["direction"],
    )
