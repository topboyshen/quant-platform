"""Freeze competing opportunities and compare three-sector portfolios against their original allocation."""

from __future__ import annotations

import gzip
import hashlib
import json
from pathlib import Path

from qp.research import patience
from qp.research.industry import BANDS, GROUPS
from qp.research.industry.panel import build_panel
from qp.research.industry.signals import observe
from qp.research.leaders.__main__ import cell
from qp.research.leaders.signals import Sample, sample
from qp.research.leaders.tape import Tape
from qp.research.patience.outcomes import score
from qp.research.persistence.signals import form as parent_form
from qp.research.personal.ledger import INITIAL, MONTHLY
from qp.research.personal.report import Row
from qp.research.precursor.study import Study, identities
from qp.research.rebound.signals import confirm, freeze, openings
from qp.research.return_sources.diagnostics import BLOCK, DRAWS, SEED
from qp.research.rotation import signals as previous
from qp.research.trend.signals import digest

from . import BOOKS, CASES, FORMAT, LINKED, PROTOCOL
from .accounts import Replay
from .diagnostics import influence, omissions, verdict
from .portfolio import random_control
from .signals import form

TABLES = (
    "signals",
    "events",
    "forecasts",
    "confirmations",
    "breadth",
    "seats",
    "comparisons",
    "field",
    "offers",
    "decisions",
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
    "attribution",
    "random",
    "influence",
    "omissions",
    "benchmarks",
)


def anchors_for(path: Path, pin: str, source: Row, trades_pin: str) -> dict[str, Row]:
    # Only commitments may cross the boundary. Never read old decisions as inputs.
    anchors = identities(path, pin, source, trades_pin, patience.FORMAT, patience.PROTOCOL, LINKED)
    content = path.read_bytes()
    if hashlib.sha256(content).hexdigest() != pin:
        raise ValueError("parent changed during read")
    data = json.loads(gzip.decompress(content))
    for k, value in anchors.items():
        value["second"] = data["bands"][k]["confirmation_root"]
    return anchors


def analyze(
    tape: Tape,
    study: Study,
    name: str,
    band: Sample,
    identity: Row,
    offers: dict[str, Row],
    fields: dict[str, list[Row]],
) -> Row:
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
    for day, field in fields.items():
        study.add("field", field, band=name, signal=day)
    study.add("offers", list(offers.values()), band=name)
    rows = []
    for e in opportunities:
        seats = openings(tape, e, band.end, 21)
        ticket = tickets[e.key]
        dates = [tape.stamp(i) if i <= band.end else None for i in range(e.t + 1, e.t + 22)]
        rows.append(score(ticket, later[e.key], seats, dates))
        study.add("seats", seats, band=name)
    study.add("comparisons", rows, band=name)
    expanded = [
        dict(x, **{k: v for k, v in offers[x["event"]].items() if k not in x}, field=fields[x["signal"]]) for x in rows
    ]
    runner = Replay(tape, study, name, band, tickets, {hi for _, hi in band.complete.values()}, offers)
    cases = {case: runner.compare(band.events, case) for case in CASES}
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
    control, paths = random_control(tape, band.start, band.end, band.events, tickets, offers, z["stats"]["C"]["profit"])
    study.add("random", paths, band=name)
    changes = influence(tape, band, tickets, offers, z)
    dropped = omissions(tape, band, tickets, offers)
    study.add("omissions", dropped, band=name)
    study.add("influence", changes, band=name)
    if digest(tickets) != root or digest(later) != late_root:
        raise ValueError("changed review")
    return {
        "from": tape.stamp(band.start),
        "through": tape.stamp(band.end),
        "parent": identity,
        "sessions": len(band.daily),
        "onsets": len(facts),
        "admitted": len(chosen),
        "events": expanded,
        "forecast_root": root,
        "confirmation_root": late_root,
        "cases": cases,
        "random": control,
        "influence": changes,
        "omissions": dropped,
        "verdict": verdict(z, control),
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
    evidence = {name: form(band.events, band.daily, panel, observations) for name, band in bands.items()}
    del panel, observations
    study = Study(
        dict(
            format=FORMAT,
            protocol=PROTOCOL,
            source={
                **upstream,
                "patience_digest": parent_pin,
                "patience_protocol": patience.PROTOCOL,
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
    r["bands"] = {
        name: analyze(tape, study, name, band, anchors[name], *evidence[name]) for name, band in bands.items()
    }
    r["table_roots"] = {key: digest(rows) for key, rows in study.tables.items()}
    r["verdict"] = dict(r["bands"]["recent"]["verdict"], early_direction=r["bands"]["early"]["verdict"]["direction"])
    return study
