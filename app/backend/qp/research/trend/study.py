"""Single registered historical experiment. No selection over strategies or parameters."""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from qp.research.full_cost.economics import amounts, paired
from qp.research.full_cost.expenses import Expense, allocate, month_end, parse
from qp.research.personal.ledger import INITIAL, MONTHLY, post_month
from qp.research.personal.market import Date
from qp.research.personal.report import Row, windows
from qp.research.return_sources.diagnostics import DRAWS, SEED

from . import PROTOCOL
from .account import BOOKS, CASES, Ledger
from .attribution import concentration, episodes, timing
from .economics import diagnostics, feasibility, periods, verdict
from .signals import Plan, Tape, digest

TABLES = (
    "signals",
    "universe",
    "decisions",
    "receipts",
    "daily",
    "events",
    "issues",
    "monthly",
    "windows",
    "episodes",
    "branches",
    "timing",
    "scenarios",
    "expenses",
    "securities",
)
FORMAT = "qp.trend.v1"


@dataclass
class Study:
    report: Row
    tables: dict[str, list[Row]] = field(default_factory=lambda: defaultdict(list))

    def add(self, table: str, case: str, rows: list[Row]) -> None:
        self.tables[table].extend({"case": case, **v} for v in rows)

    def save(self, case: str, start: str, mode: str, k: str, m: Row) -> None:
        tag = {"case": case, "start": start, "flow": mode, "book": k}
        self.tables["monthly"].append(
            {**tag, **{p: v for p, v in m.items() if p not in ("events", "issues", "positions", "attribution")}}
        )
        self.tables["issues"].extend({**tag, **issue} for issue in m["issues"])
        if start == "full":
            self.tables["events"].extend({**tag, **e} for e in m["events"])
            self.tables["securities"].extend(
                {**tag, "month": m["month"], "code": code, "gross": gross} for code, gross in m["attribution"].items()
            )


def _run(
    tape: Tape, plans: dict[Date, Plan], case: str, start: str, groups: list[list[Date]], mode: str, study: Study
) -> tuple[dict[str, Ledger], dict[str, list[Row]]]:
    track = start == "full" and mode == "hold"
    books = {k: Ledger(tape, plans, k, case, withdraw=mode != "hold", track=track) for k in BOOKS}
    if track:
        books["B"] = Ledger(tape, plans, "B", case, track=True)
    ledgers: dict[str, list[Row]] = defaultdict(list)
    for group in groups:
        complete = str(group[0])[:7] in tape.market.complete_months
        if mode == "matched":
            statements = post_month([*books.values()], group, {}, complete=complete)
            if len({s["paid"] for s in statements}) != 1:
                raise ValueError("cash flows diverged")
        else:
            statements = [b.run_month(group, {}, complete=complete) for b in books.values()]
        for k, m in zip(books, statements, strict=True):
            ledgers[k].append(m)
            study.save(case, start, mode, k, m)
    for k, b in books.items():
        change = math.fsum(s["net"] - s["paid"] for s in ledgers[k])
        if abs(change + INITIAL - b.balance) > 0.01:
            raise ValueError("cash reconciliation failed")
    return books, ledgers


def _withdraw(
    tape: Tape, plans: dict[Date, Plan], case: str, start: str, groups: list[list[Date]], study: Study
) -> Row:
    row = {}
    for mode in ("individual", "matched"):
        books, ledgers = _run(tape, plans, case, start, groups, mode, study)
        for k, b in books.items():
            row[f"{k}_{mode}_end"] = round(b.balance, 4)
            row[f"{k}_{mode}_shortfalls"] = b.shortfalls
            if mode == "individual":
                row[k + "_gap"] = round(math.fsum(m["gap"] for m in ledgers[k]), 4)
        if mode == "matched":
            row["matched_paid"] = round(math.fsum(m["paid"] for m in ledgers["T"]), 4)
            row["matched_spread"] = round(books["T"].balance - books["M"].balance, 4)
    return row


def _decisions(tape: Tape, plans: dict[Date, Plan]) -> list[Row]:
    result: list[Row] = []
    for i, d in enumerate(tape.market.sessions):
        p = plans[d]
        vol = tape.history.plans[d].equal if p.reselect and i % 60 == 0 else None
        row = {
            **p.record(),
            "execution": str(d),
            "L_rebuild_vol": vol,
            "L_interim": p.reselect and i % 60 != 0,
            "previous": result[-1]["seal"] if result else None,
        }
        row["seal"] = digest(row)
        result.append(row)
    return result


def _continuous(
    tape: Tape,
    plans: dict[Date, Plan],
    case: str,
    study: Study,
    books: dict[str, Ledger],
    ledgers: dict[str, list[Row]],
    rolling: list[Row],
    draw: Row,
    entries: list[Expense],
) -> Row:
    stats = {k: {**b.stats(ledgers[k]), **concentration(tape, b)} for k, b in books.items()}
    for k, b in books.items():
        study.tables["daily"].extend({"case": case, "book": k, **r} for r in b.daily)
    previous = None
    for i, decision in enumerate(study.tables["decisions"]):
        receipt = {
            "case": case,
            "day": decision["execution"],
            "decision": decision["seal"],
            "previous": previous,
            "accounts": digest({k: b.daily[i] for k, b in books.items()}),
        }
        previous = receipt["seal"] = digest(receipt)
        study.tables["receipts"].append(receipt)
    a, b = books["T"], books["M"]
    months = paired(ledgers["T"], ledgers["M"])
    external = allocate(entries, "Mr", "L", months, b.daily)
    study.add("expenses", case, external["entries"])
    results = diagnostics(months, a.daily, b.daily, rolling)
    study.add("scenarios", case, results["cases"])
    spans, branch_rows = episodes(a, tape)
    study.add("episodes", case, spans)
    study.add("branches", case, branch_rows)
    attribution, parts = timing(tape, plans, a, b)
    study.add("timing", case, parts)
    closed = [s for s in spans if s["closed"]]
    lost = [s for s in closed if s["net"] <= 0]
    if case == "standard":
        study.report["feasibility"] = feasibility(periods(a.daily, b.daily, months))
    return {
        "stats": stats,
        "months": months,
        "external": external,
        "economics": results,
        "comparisons": {k: amounts(paired(ledgers["T"], ledgers[k])) for k in ("M", "K", "L")},
        "episodes": spans,
        "closed": len(closed),
        "losing": len(lost),
        "worst": sorted(closed, key=lambda v: v["net"])[:5],
        "attribution": attribution,
        "withdrawals": {
            k: {
                "full": sum(r[k + "_gap"] == 0 for r in rolling),
                "preserved": sum(r[k + "_gap"] == 0 and r[k + "_individual_end"] >= INITIAL for r in rolling),
            }
            for k in BOOKS
        },
        "continuous_draw": draw,
        "windows": rolling,
        "receipt": previous,
        "daily": [
            {
                "day": d["day"],
                **{
                    k: {
                        f: b.daily[i][f]
                        for f in (
                            "nav",
                            "exposure",
                            "drawdown",
                            "cash",
                            "receivable",
                            "level",
                            "base",
                            "target",
                            "unfilled_value",
                            "unpriced",
                            "decision",
                            "mode",
                            "buys",
                            "sells",
                        )
                    }
                    for k, b in books.items()
                    if k in BOOKS
                },
            }
            for i, d in enumerate(a.daily)
        ],
    }


def build(tape: Tape, scope: Row, *, expenses: Path | None = None) -> Study:
    market = tape.market
    first, last = str(market.sessions[0]), str(market.sessions[-1])
    if scope.get("point_in_time") is not False or not market.complete_months:
        raise ValueError("historical diagnostic requires a fixed snapshot and complete months")
    entries = parse(
        expenses,
        first[:7] + "-01" if first[:7] in market.complete_months else first,
        month_end({"through": last, "complete": last[:7] in market.complete_months}),
    )
    signals = [s.evidence for s in tape.observations]
    study = Study(
        {
            "format": FORMAT,
            "protocol_sha256": PROTOCOL,
            "manifest": market.manifest,
            "scope": scope,
            "initial": INITIAL,
            "monthly_target": MONTHLY,
            "from": first,
            "through": last,
            "sessions": len(market.sessions),
            "signals": signals,
            "simulation_only": True,
            "promotion_allowed": False,
            "forward_trials_added": 0,
            "actual_net": None,
            "personal_loss_limit": None,
            "quotes_verified": False,
            "taxes_verified": False,
            "receipt_verified": False,
            "draws": DRAWS,
            "seed": SEED,
            "cases": {},
        }
    )
    study.tables["universe"] = tape.candidates
    study.tables["signals"] = signals
    paths = [(start, groups, tape.plans([d for g in groups for d in g])) for start, groups in windows(market)]
    study.tables["decisions"] = _decisions(tape, paths[-1][2])
    for case in CASES:
        rolling: list[Row] = []
        for start, groups, plans in paths:
            books, ledgers = _run(tape, plans, case, start, groups, "hold", study)
            draw = _withdraw(tape, plans, case, start, groups, study)
            if start == "full":
                study.report["cases"][case] = _continuous(
                    tape, plans, case, study, books, ledgers, rolling, draw, entries
                )
                continue
            row = {
                "start": start,
                "through": str(groups[-1][-1]),
                **amounts(paired(ledgers["T"], ledgers["M"])),
                **draw,
            }
            for k, b in books.items():
                row[k + "_end"] = round(b.balance, 4)
                row[k + "_drawdown"] = b.assets.maximum
                row[k + "_shortfalls"] = b.shortfalls
            rolling.append(row)
        study.add("windows", case, rolling)
    study.report["verdict"] = verdict(study.report["cases"])
    return study
