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
from typing import ClassVar

from qp.research import restart
from qp.research.full_cost.economics import amounts
from qp.research.industry import BANDS, GROUPS
from qp.research.industry.panel import build_panel
from qp.research.industry.signals import observe
from qp.research.leaders.__main__ import cell
from qp.research.leaders.inference import bridge, costs
from qp.research.leaders.signals import Event, Sample, allocate, sample
from qp.research.leaders.tape import Tape
from qp.research.persistence.signals import form as parent_form
from qp.research.personal.ledger import INITIAL, MONTHLY
from qp.research.personal.report import Row
from qp.research.restart.portfolio import selected
from qp.research.restart.signals import freeze as confirm
from qp.research.return_sources.diagnostics import BLOCK, DRAWS, SEED
from qp.research.rotation import signals as previous
from qp.research.rotation.exposure import explain, legs, match
from qp.research.rotation.portfolio import Ledger
from qp.research.trend.signals import digest

from . import BOOKS, CASES, FORMAT, PROTOCOL
from .outcomes import contributions, describe, score
from .portfolio import random_control, run
from .signals import freeze

TABLES = (
    "signals",
    "events",
    "forecasts",
    "comparisons",
    "breakdown",
    "breadth",
    "universe",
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
)
LINKED = ("S", "I")


@dataclass
class Study:
    report: Row
    tables: dict[str, list[Row]] = field(default_factory=lambda: {k: [] for k in TABLES})

    def add(self, name: str, rows: list[Row], **keys: str) -> None:
        self.tables[name].extend({**keys, **row} for row in rows)


def parent_identity(path: Path, pin: str, source: Row, trades_pin: str) -> dict[str, Row]:
    return identities(path, pin, source, trades_pin, restart.FORMAT, restart.PROTOCOL, LINKED)


def identities(
    path: Path, pin: str, source: Row, trades_pin: str, fmt: str, protocol: str, linked: tuple[str, ...]
) -> dict[str, Row]:
    """Only return identity checks, never labels or decisions."""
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
        r["format"] != fmt
        or r["protocol"] != protocol
        or any(r["source"].get(k) != v for k, v in source.items())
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
            predictions=b["parent"]["predictions"],
            confirmation=b["forecast_root"],
            fills=digest(
                [r for r in archived if r["band"] == name and r["case"] == "standard" and r["book"] in linked]
            ),
            events=b["parent"]["events"],
            accounts=digest({k: (z["stats"][k], z["daily"][k]) for k in linked}),
        )
    return identities


@dataclass
class Replay:
    tape: Tape
    study: Study
    name: str
    band: Sample
    tickets: dict[str, Row]
    ends: set[int]

    books: ClassVar[tuple[str, ...]] = BOOKS
    primary: ClassVar[str] = "P"
    control: ClassVar[str] = "I"

    def execute(
        self, lo: int, hi: int, events: list[Event], book: str, case: str, draw: bool, trace: bool
    ) -> tuple[Row, Ledger]:
        return run(self.tape, lo, hi, events, self.ends, self.tickets, book, case, draw=draw, trace=trace)

    def contributions(self, events: list[Event], logs: dict[str, Ledger], stats: dict[str, Row]) -> list[Row]:
        return attribute(events, logs, stats)

    def supplement(self, values: dict[str, list[Row]], case: str) -> Row:
        return {}

    def accounts(
        self, case: str, start: str, lo: int, hi: int, events: list[Event], draw: bool
    ) -> tuple[dict[str, Row], dict[str, Ledger]]:
        full = start == "full" and not draw
        stats = {}
        logs = {}
        for book in self.books:
            state, journal = self.execute(lo, hi, events, book, case, draw, full)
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
            econ = amounts(bridge(logs[self.primary].months, logs[self.control].months))
            row: Row = dict(start=start, through=self.tape.stamp(hi), admitted=[e.key for e in events], **econ)
            for b in self.books:
                for k in ("profit", "drawdown", "blocked", "retries"):
                    row[b + "_" + k] = stats[b][k]
                for k in ("paid", "gap", "nav"):
                    row[b + "_" + k] = draw[b][k]
            result.append(row)
        self.study.add("windows", result, band=self.name, case=case)
        return result

    def compare(self, events: list[Event], case: str) -> Row:
        stats, logs = self.accounts(case, "full", self.band.start, self.band.end, events, False)
        months = bridge(logs[self.primary].months, logs[self.control].months)
        windows = self.rolling(case)
        econ, charges = costs(months, windows)
        payouts = {
            b: dict(
                full=sum(x[b + "_gap"] == 0 for x in windows),
                median_gap=median(x[b + "_gap"] for x in windows),
                preserve=sum(x[b + "_gap"] == 0 and x[b + "_nav"] >= INITIAL for x in windows),
            )
            for b in self.books
        }
        values = {b: legs(j) for b, j in logs.items()}
        equal = {}
        for b in self.books:
            self.study.add("legs", values[b], band=self.name, case=case, book=b)
            if b != self.primary:
                paired = [match(x, y) for x, y in zip(values[self.primary], values[b], strict=True)]
                self.study.add("matched", paired, band=self.name, case=case, book=b)
                equal[b] = explain(paired, list(self.band.complete), intervals=b == self.control)
        self.study.add("costs", charges, band=self.name, case=case)
        allocations = self.contributions(events, logs, stats)
        self.study.add("attribution", allocations, band=self.name, case=case)
        return dict(
            stats=stats,
            months=months,
            windows=windows,
            economics=econ,
            costs=charges,
            payouts=payouts,
            equal=equal,
            **self.supplement(values, case),
            attribution=allocations,
            daily={k: j.daily for k, j in logs.items()} if case == "standard" else {},
        )


def attribute(events: list[Event], logs: dict[str, Ledger], stats: dict[str, Row]) -> list[Row]:
    holdings = {b: {(r["event"], r["code"]): r["net"] for r in j.holdings} for b, j in logs.items()}
    rows = []
    for e in events:
        sums = {b: round(sum(v for (key, _), v in values.items() if key == e.key), 2) for b, values in holdings.items()}
        rows.append(
            dict(
                event=e.key,
                group=e.group,
                **sums,
                selection=round(sums["P"] - sums["I"], 2),
                timing=round(sums["I"] - sums["S"], 2),
                total=round(sums["P"] - sums["S"], 2),
            )
        )
    if any(round(sum(r[b] for r in rows), 2) != stats[b]["profit"] for b in BOOKS):
        raise ValueError("unexplained event profit")
    return rows


def verdict(z: Row, test: Row, control: Row) -> Row:
    stats = z["stats"]
    spread = z["economics"]["spread"]
    matched = z["equal"]["I"]["matched"]
    profit = stats["P"]["profit"]
    stop = min(profit, spread, matched) <= 0
    return dict(
        status="stop" if stop else "insufficient",
        promotion_allowed=False,
        stop=stop,
        direction=spread,
        matched=matched,
        profit=profit,
        sparse=test["sparse"],
        above_random=profit > control["median"],
        above_simple=all(profit > stats[k]["profit"] for k in ("I", "S")),
        drawdown_flag=stats["P"]["drawdown"] > min(stats["I"]["drawdown"], 0.15),
    )


def analyze(tape: Tape, study: Study, name: str, band: Sample, identity: Row) -> Row:
    if len(band.complete) < 12 or next(iter(band.complete.values()))[0] != band.start:
        raise ValueError("insufficient full months")
    facts, _, prior = parent_form(tape.stocks, band)
    predictions, breadth, old = previous.form(tape, band, prior)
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
    windows: dict[str, dict[str, list[float]]] = {}
    for p in breadth:
        windows.setdefault(p["event"], {})[p["code"]] = p["prices"]
    study.add("breadth", breadth, band=name)
    tickets = {}
    for e in opportunities:
        peers = windows.get(e.key, {c: [] for c in e.eligible() if c not in e.picks["A"]})
        tickets[e.key] = freeze(tape, e, old[e.key], peers, band.end, decisions[e.key])
    study.add("forecasts", list(tickets.values()), band=name)
    root = digest(tickets)
    # Don't expose a tenth-close decision to the early accounts. Only the S branch can use delayed.
    late = {e.key: confirm(tape, e, old[e.key], band.end, decisions[e.key])[0] for e in opportunities}
    if digest(late) != identity["confirmation"]:
        raise ValueError("changed parent confirmation")
    plans = {key: dict(ticket, delayed=selected(late[key], "S")) for key, ticket in tickets.items()}
    rows = []
    for e in opportunities:
        row, panel = score(tape, e, band.end, tickets[e.key], late[e.key])
        rows.append(row)
        study.add("universe", panel, band=name)
    tests, checks = describe(rows, list(band.complete))
    study.add("diagnostics", [dict(scope=k, **v) for k, v in tests.items()], band=name)
    study.add("robustness", checks, band=name)
    runner = Replay(tape, study, name, band, plans, {hi for _, hi in band.complete.values()})
    cases = {case: runner.compare(chosen, case) for case in CASES}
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
    control, paths = random_control(tape, band.start, band.end, chosen, plans, z["stats"]["P"]["profit"])
    study.add("random", paths, band=name)
    holdings = {
        (x["event"], x["code"], x["book"]): x["net"]
        for x in study.tables["holdings"]
        if x["band"] == name and x["case"] == "standard"
    }
    for row in rows:
        for seat in row["seats"]:
            seat["by_book"] = {k: holdings.get((row["event"], seat["code"], k)) for k in BOOKS}
            seat["net"] = seat["by_book"]["P"]
            study.add("seats", [dict(event=row["event"], seal=row["seal"], **seat)], band=name)
    breakdown, comparisons = contributions(rows, z["attribution"])
    study.add("comparisons", comparisons, band=name)
    study.add("breakdown", breakdown, band=name)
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
        "test": tests["admitted"],
        "all_test": tests["all"],
        "robustness": checks,
        "cases": cases,
        "breakdown": breakdown,
        "random": control,
        "verdict": verdict(z, tests["admitted"], control),
    }


def build(tape: Tape, source: Row, signal_root: str, parent: Path, parent_pin: str, trades_pin: str) -> Study:
    upstream = {
        **source,
        "execution_digest": tape.pin,
        "industry_root": signal_root,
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
                "restart_digest": parent_pin,
                "restart_protocol": restart.PROTOCOL,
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
    r["verdict"] = dict(r["bands"]["recent"]["verdict"], early_direction=r["bands"]["early"]["verdict"]["direction"])
    return study
