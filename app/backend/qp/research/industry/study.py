"""One locked hypothesis, two separate clocks, and no promotion from reused observations."""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from statistics import median

from qp.research.full_cost.economics import amounts, paired
from qp.research.personal.ledger import INITIAL, MONTHLY
from qp.research.personal.market import Date, Market
from qp.research.personal.report import Row, windows
from qp.research.return_sources.diagnostics import BLOCK, DRAWS, SEED
from qp.research.trend.economics import diagnostics
from qp.research.trend.signals import digest

from . import BANDS, BOOKS, BY_CODE, CASES, GROUPS, PROTOCOL
from .account import Band, Ledger
from .effects import components, concentration, contrast, cycle_evidence, realized
from .members import Stocks
from .panel import Panel, build_panel
from .signals import Observation, observe

FORMAT = "qp.industry.v1"
TABLES = (
    "coverage",
    "industries",
    "universe",
    "signals",
    "decisions",
    "cycles",
    "outcomes",
    "contrasts",
    "daily",
    "events",
    "issues",
    "monthly",
    "receipts",
    "windows",
    "securities",
    "blocks",
    "scenarios",
)
FIELDS = (
    "group",
    "reason",
    "members",
    "n",
    "advances",
    "declines",
    "unchanged",
    "breadth",
    "prior_breadth",
    "ew20",
    "weighted20",
    "share",
    "prior_share",
    "streak",
    "diffusion",
    "narrow",
    "active",
    "weight",
    "expected_weight",
    "above",
    "above_before",
)


@dataclass
class Study:
    report: Row
    tables: dict[str, list[Row]] = field(default_factory=lambda: defaultdict(list))

    def add(self, table: str, rows: list[Row], **tag: str) -> None:
        self.tables[table].extend({**tag, **r} for r in rows)

    def save(self, m: Row, **tag: str) -> None:
        self.tables["monthly"].append(
            {**tag, **{k: v for k, v in m.items() if k not in ("positions", "events", "issues", "attribution")}}
        )
        self.add("issues", m["issues"], **tag)
        if tag["start"] == "full":
            self.add("events", m["events"], **tag)
            self.tables["securities"].extend(
                {**tag, "month": m["month"], "code": c, "gross": gross} for c, gross in m["attribution"].items()
            )


def run(
    study: Study, band: Band, case: str, start: str, months: list[list[Date]], flow: str
) -> tuple[dict[str, Ledger], dict[str, list[Row]]]:
    track = flow == "hold" and start == "full"
    books = {k: Ledger(band, k, case, withdraw=flow == "draw", track=track) for k in BOOKS}
    ledgers: dict[str, list[Row]] = defaultdict(list)
    for days in months:
        complete = str(days[-1])[:7] in band.market.complete_months
        for k, book in books.items():
            m = book.run_month(days, {}, complete=complete)
            ledgers[k].append(m)
            study.save(m, band=band.name, case=case, start=start, flow=flow, book=k)
    for k, book in books.items():
        profit = math.fsum(m["net"] - m["paid"] for m in ledgers[k])
        if abs(profit + INITIAL - book.balance) > 0.01:
            raise ValueError("unbalanced account")
    return books, ledgers


def receipts(study: Study, name: str, case: str, decisions: list[Row], books: dict[str, Ledger]) -> str:
    previous: str | None = None
    for k, b in books.items():
        study.add("daily", b.daily, band=name, case=case, book=k)
    for i, plan in enumerate(decisions):
        r: Row = {
            "band": name,
            "case": case,
            "day": plan["execution"],
            "decision": plan["seal"],
            "previous": previous,
            "accounts": digest({k: b.daily[i] for k, b in books.items()}),
        }
        r["seal"] = previous = digest(r)
        study.tables["receipts"].append(r)
    if not previous:
        raise ValueError("no receipts")
    return previous


def replay(study: Study, band: Band, case: str, decisions: list[Row], cycles: list[Row]) -> Row:
    tag = dict(band=band.name, case=case)
    rolling: list[Row] = []
    for start, groups in windows(band.market):
        books, ledgers = run(study, band, case, start, groups, "hold")
        cash, draws = run(study, band, case, start, groups, "draw")
        months = paired(ledgers["D"], ledgers["P"])
        pressure = {}
        for k in BOOKS:
            pressure[k + "_gap"] = round(math.fsum(m["gap"] for m in draws[k]), 4)
            pressure[k + "_end"] = round(cash[k].balance, 4)
        if start != "full":
            rolling.append(
                {
                    "start": start,
                    "through": months[-1]["through"],
                    **amounts(months),
                    **pressure,
                    **{k + "_net": round(books[k].balance - INITIAL, 4) for k in BOOKS},
                    **{k + "_dd": books[k].assets.maximum for k in BOOKS},
                }
            )
            continue

        stats = {k: {**b.stats(ledgers[k]), **concentration(b)} for k, b in books.items()}
        root = receipts(study, band.name, case, decisions, books)
        economic = diagnostics(months, books["D"].daily, books["P"].daily, rolling)
        blocks = realized(cycles, books["D"], books["P"])
        if abs(blocks[-1]["cumulative"] - economic["spread"]) > 0.01:
            raise ValueError("unbalanced blocks")
        withdrawals = {
            k: {
                "all_paid": sum(r[k + "_gap"] == 0 for r in rolling),
                "preserved": sum(r[k + "_gap"] == 0 and r[k + "_end"] >= INITIAL for r in rolling),
                "median_gap": median(r[k + "_gap"] for r in rolling),
                "continuous_gap": pressure[k + "_gap"],
                "continuous_end": pressure[k + "_end"],
            }
            for k in BOOKS
        }
        study.add("windows", rolling, **tag)
        study.add("scenarios", economic["cases"], **tag)
        study.add("blocks", blocks, **tag)
        return {
            "stats": stats,
            "economics": economic,
            "months": months,
            "rolling": rolling,
            "withdrawals": withdrawals,
            "comparisons": {k: amounts(paired(ledgers["D"], ledgers[k])) for k in BOOKS if k != "D"},
            "receipt": root,
            "blocks": blocks,
            "components": components(ledgers, stats),
            "daily": [
                [r["day"], *[books[k].daily[i]["nav"] for k in BOOKS], *[books[k].daily[i]["exposure"] for k in BOOKS]]
                for i, r in enumerate(books["D"].daily)
            ],
        }
    raise ValueError("no continuous path")


def evaluate(cases: dict[str, Row]) -> Row:
    base = cases["standard"]
    stops = base["economics"]["spread"] <= 0
    pause = []
    for case, r in cases.items():
        loss = r["stats"]["D"]["drawdown"]
        if loss > 0.15 or loss > r["stats"]["P"]["drawdown"]:
            pause.append(case)
    return {
        "stop": stops,
        "pause": pause,
        "status": "stop" if stops else "pause" if pause else "insufficient",
        "beaten_by": [k for k, r in base["comparisons"].items() if r["spread"] <= 0],
        "promotion_allowed": False,
    }


def compare(study: Study, band: Band, stocks: Stocks, panel: Panel) -> Row:
    decisions = band.decisions()
    study.add("decisions", decisions, band=band.name)
    cycles, outcomes = cycle_evidence(band, decisions, stocks, panel)
    contrasts = contrast(outcomes)
    study.add("cycles", cycles, band=band.name)
    study.add("outcomes", outcomes, band=band.name)
    study.add("contrasts", contrasts, band=band.name)
    cases = {case: replay(study, band, case, decisions, cycles) for case in CASES}
    selected = [r for r in cycles if r["reselect"]]
    return {
        "cases": cases,
        "cycles": cycles,
        "outcomes": outcomes,
        "contrasts": contrasts,
        "sessions": len(decisions),
        "from": decisions[0]["execution"],
        "through": decisions[-1]["execution"],
        "selected": len(selected),
        "changed": sum(bool(r["added"]) for r in selected),
        "empty": sum(not r["leaders"] for r in selected),
        "fills": sum(len(r["fills"]) for r in selected),
        "verdict": evaluate(cases),
    }


def market_history(panel: Panel, signals: list[Observation], coverage: list[Row]) -> Row:
    prices = {str(s.day): s.rows for s in signals}
    history = []
    for cov in coverage:
        lookup = panel.lookup[Date.fromisoformat(cov["day"])]
        today = prices.get(cov["day"], {})
        history.append(
            {
                **cov,
                "industry": [[r[k] for k in FIELDS] for r in lookup.values()],
                "etf": {
                    c: {
                        k: r[k]
                        for k in (
                            "status",
                            "price",
                            "leader",
                            "transition",
                            "streak",
                            "ret60",
                            "joint_days",
                            "price_days",
                            "common",
                        )
                    }
                    for c, r in today.items()
                },
            }
        )
    return {
        "fields": FIELDS,
        "history": history,
        "status": dict(Counter(x["reason"] or "usable" for x in coverage)),
        "mapping": {code: {"group": group, "label": GROUPS[group][1]} for code, group in BY_CODE.items()},
    }


def build(market: Market, scope: Row, stocks: Stocks) -> Study:
    panel = build_panel(stocks)
    signals = observe(market, panel)
    coverage = [c for c in panel.coverage if c["day"] >= "2020-01-02"]
    study = Study(
        {
            "format": FORMAT,
            "protocol": PROTOCOL,
            "source": scope,
            "initial": INITIAL,
            "withdrawal": MONTHLY,
            "forward_samples": 0,
            "actual_expenses": False,
            "promotion_allowed": False,
            "historical": True,
            "seed": SEED,
            "block": BLOCK,
            "draws": DRAWS,
            "market": market_history(panel, signals, coverage),
            "signal_root": signals[-1].record["seal"],
            "books": BOOKS,
        }
    )
    study.tables["coverage"] = coverage
    study.tables["industries"] = panel.industries
    study.tables["signals"] = [s.record for s in signals]
    study.tables["universe"] = [r for s in signals for r in s.rows.values()]
    study.report["bands"] = {
        name: compare(study, Band.select(name, limits, market, signals), stocks, panel)
        for name, limits in BANDS.items()
    }
    study.report["verdict"] = study.report["bands"]["recent"]["verdict"]
    return study
