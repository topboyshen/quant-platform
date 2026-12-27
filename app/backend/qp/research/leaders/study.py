"""Run the pre-registered historical diagnostic on two disjoint clocks."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from statistics import median

from qp.research.full_cost.economics import amounts
from qp.research.industry import BANDS, GROUPS
from qp.research.industry.panel import build_panel
from qp.research.industry.signals import observe
from qp.research.personal.ledger import INITIAL, MONTHLY
from qp.research.personal.report import Row
from qp.research.return_sources.diagnostics import BLOCK, DRAWS, SEED

from . import BOOKS, CASES, FORMAT, HORIZONS, PROTOCOL
from .account import Journal, run
from .effects import breakdown, describe, outcome
from .inference import bridge, costs, randomized, verdict
from .signals import Event, Sample, allocate, sample
from .tape import Tape

TABLES = (
    "signals",
    "events",
    "rosters",
    "outcomes",
    "individual",
    "contrasts",
    "daily",
    "trades",
    "issues",
    "holdings",
    "monthly",
    "accounts",
    "windows",
    "costs",
    "attribution",
    "random",
)


@dataclass
class Study:
    report: Row
    tables: dict[str, list[Row]] = field(default_factory=lambda: {k: [] for k in TABLES})

    def add(self, table: str, rows: list[Row], **keys: str) -> None:
        self.tables[table].extend({**keys, **row} for row in rows)


def observations(
    tape: Tape, study: Study, name: str, band: Sample, decisions: dict[str, str]
) -> tuple[list[Row], list[Row], list[Row]]:
    facts = []
    cohort = []
    study.add("signals", band.daily, band=name)
    for e in band.events:
        entry = e.t + 1
        eligible = e.eligible()
        reason = decisions[e.key]
        fact = dict(
            event=e.key,
            group=e.group,
            etf=e.etf,
            signal=tape.stamp(e.t),
            entry=tape.stamp(entry),
            common=e.common,
            members=len(e.members),
            eligible=len(eligible),
            admission=reason,
            picks=e.picks,
            names={c: e.members[c]["name"] for k, codes in e.picks.items() if k != "F" for c in codes},
            seal=e.seal,
        )
        facts.append(fact)
        study.add("rosters", list(e.members.values()), band=name)
        for horizon in HORIZONS:
            group, individual = outcome(tape, e, band.end, horizon, reason)
            cohort.append(group)
            study.add("individual", individual, band=name)
    summaries = [describe(cohort, h, accepted) for accepted in (False, True) for h in HORIZONS]
    study.add("events", facts, band=name)
    study.add("outcomes", cohort, band=name)
    study.add("contrasts", summaries, band=name)
    return facts, cohort, summaries


def accounts(
    tape: Tape,
    study: Study,
    name: str,
    case: str,
    start: str,
    lo: int,
    hi: int,
    events: list[Event],
    ends: set[int],
    draw: bool,
) -> tuple[dict[str, Row], dict[str, Journal]]:
    results = {}
    journals = {}
    full = start == "full" and not draw
    for book in BOOKS:
        stats, journal = run(tape, lo, hi, events, ends, book, case, draw=draw, trace=full)
        results[book] = stats
        journals[book] = journal
        label = dict(band=name, case=case, book=book, start=start, flow="draw" if draw else "hold")
        study.add("accounts", [stats], **label)
        study.add("monthly", journal.months, **label)
        if full:
            for table in ("daily", "trades", "issues", "holdings"):
                study.add(table, getattr(journal, table), band=name, case=case, book=book)
    return results, journals


def rolling(tape: Tape, study: Study, name: str, case: str, band: Sample, ends: set[int]) -> list[Row]:
    rows = []
    calendar = list(band.complete.items())
    for i in range(len(calendar) - 11):
        month, (lo, _) = calendar[i]
        hi = calendar[i + 11][1][1]
        decisions = allocate(band.events, lo, hi)
        chosen = [e for e in band.events if decisions.get(e.key) == "admitted"]
        stats, journals = accounts(tape, study, name, case, month, lo, hi, chosen, ends, False)
        withdrawal, _ = accounts(tape, study, name, case, month, lo, hi, chosen, ends, True)
        economic = amounts(bridge(journals["A"].months, journals["M"].months))
        row: Row = dict(start=month, through=tape.stamp(hi), admitted=[x.key for x in chosen], **economic)
        for k in BOOKS:
            for field_name in ("profit", "drawdown", "blocked", "retries"):
                row[k + "_" + field_name] = stats[k][field_name]
            for field_name in ("paid", "gap", "nav"):
                row[k + "_" + field_name] = withdrawal[k][field_name]
        rows.append(row)
    study.add("windows", rows, band=name, case=case)
    return rows


def compare(tape: Tape, study: Study, name: str, band: Sample, case: str, chosen: list[Event]) -> Row:
    ends = {hi for _, hi in band.complete.values()}
    stats, logs = accounts(tape, study, name, case, "full", band.start, band.end, chosen, ends, False)
    months = bridge(logs["A"].months, logs["M"].months)
    windows = rolling(tape, study, name, case, band, ends)
    economic, estimated = costs(months, windows)
    study.add("costs", estimated, band=name, case=case)
    realized = [dict(book=book, **r) for book in ("A", "M") for r in logs[book].holdings]
    attribution, impact = breakdown(realized, stats["A"]["profit"], stats["M"]["profit"])
    study.add("attribution", attribution, band=name, case=case)
    n = len(windows)
    payouts = {
        book: dict(
            full=sum(x[book + "_gap"] == 0 for x in windows),
            preserve=sum(x[book + "_gap"] == 0 and x[book + "_nav"] >= INITIAL for x in windows),
            median_gap=median(x[book + "_gap"] for x in windows),
        )
        for book in BOOKS
    }
    return dict(
        stats=stats,
        economics=economic,
        costs=estimated,
        months=months,
        impact=impact,
        windows=windows,
        payouts=payouts,
        rolling=dict(
            count=n,
            wins=sum(r["spread"] > 0 for r in windows),
            ties=sum(r["spread"] == 0 for r in windows),
            median=median(x["spread"] for x in windows),
        ),
        attribution=attribution,
        daily={k: logs[k].daily for k in BOOKS} if case == "standard" else {},
    )


def analyze(tape: Tape, study: Study, name: str, band: Sample) -> Row:
    if len(band.complete) < 12 or next(iter(band.complete.values()))[0] != band.start:
        raise ValueError("insufficient synchronized history")
    decisions = allocate(band.events, band.start, band.end)
    admitted = [e for e in band.events if decisions[e.key] == "admitted"]
    events, cohorts, contrasts = observations(tape, study, name, band, decisions)
    cases = {key: compare(tape, study, name, band, key, admitted) for key in CASES}
    null, paths = randomized(tape, band.start, band.end, admitted, cases["standard"]["stats"]["A"]["profit"])
    study.add("random", paths, band=name)
    return {
        "from": tape.stamp(band.start),
        "through": tape.stamp(band.end),
        "sessions": len(band.daily),
        "signal_root": band.daily[-1]["seal"],
        "onsets": len(events),
        "admitted": len(admitted),
        "admission": dict(Counter(decisions.values())),
        "events": events,
        "outcomes": cohorts,
        "contrasts": contrasts,
        "cases": cases,
        "random": null,
        "verdict": verdict(cases),
    }


def build(tape: Tape, source: Row, signal_root: str) -> Study:
    panel = build_panel(tape.stocks)
    observations = observe(tape.market, panel)
    if observations[-1].record["seal"] != signal_root:
        raise ValueError("parent signal chain differs")
    samples = {name: sample(tape, panel, observations, bounds) for name, bounds in BANDS.items()}
    del panel, observations
    report: Row = dict(
        format=FORMAT,
        protocol=PROTOCOL,
        initial=INITIAL,
        withdrawal=MONTHLY,
        source={**source, "execution_digest": tape.pin, "industry_root": signal_root},
        books=BOOKS,
        groups=GROUPS,
        seed=SEED,
        block=BLOCK,
        draws=DRAWS,
        historical=True,
        promotion_allowed=False,
        actual_expenses=False,
        forward_samples=0,
    )
    study = Study(report)
    report["bands"] = {name: analyze(tape, study, name, band) for name, band in samples.items()}
    report["verdict"] = report["bands"]["recent"]["verdict"]
    return study
