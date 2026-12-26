"""Run the historical controls from the same calendar and starting cash."""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from pathlib import Path
from statistics import fmean

from qp.research.personal.ledger import INITIAL, MONTHLY, post_month
from qp.research.personal.market import Date, Market
from qp.research.personal.receipts import reconcile
from qp.research.personal.report import Row, windows

from .account import ADVERSE, DOUBLE, STANDARD, Book, History, Rates
from .economics import amounts, paired, scenarios, screen
from .expenses import Expense, allocate, month_end, parse

PROTOCOL = "447140f2f5669770e77efdd9a30321c9f97b0470cddefdbe338ecdabb0b46af3"
FORMAT = "qp.costs.v1"
DETAILS = ("attribution", "positions", "events", "issues")
TABLES = ("monthly", "checks", "daily", "events", "issues", "windows", "scenarios", "expenses", "review")


@dataclass
class Study:
    report: Row
    tables: dict[str, list[Row]] = field(default_factory=lambda: defaultdict(list))

    def save(self, cost: str, start: str, mode: str, key: str, m: Row) -> None:
        tags = {"cost": cost, "start": start, "mode": mode, "book": key}
        self.tables["monthly"].append({**tags, **{k: v for k, v in m.items() if k not in DETAILS}})
        self.tables["issues"].extend({**tags, **i} for i in m["issues"])
        if start == "full":
            self.tables["events"].extend({**tags, **t} for t in m["events"] if t["kind"] != "rebalance")


def _draw(
    study: Study, history: History, rates: dict[str, Rates], name: str, start: str, groups: list[list[Date]]
) -> Row:
    result = {}
    for mode in ("individual", "matched"):
        accounts = [Book(history.market, k, rates[k], history=history, withdraw=True) for k in ("Mr", "L")]
        paid = [0.0, 0.0]
        pnl = [0.0, 0.0]
        for group in groups:
            if mode == "individual":
                statements = [post_month([b], group, {}, complete=True)[0] for b in accounts]
            else:
                statements = post_month([*accounts], group, {}, complete=True)
                if statements[0]["paid"] != statements[1]["paid"]:
                    raise ValueError("unequal withdrawals")
            for index, m in enumerate(statements):
                study.save(name, start, mode, accounts[index].key, m)
                paid[index] += m["paid"]
                pnl[index] += m["net"]
        for i, b in enumerate(accounts):
            if abs(pnl[i] - b.balance - paid[i] + INITIAL) > 0.005:
                raise ValueError("withdrawal reconciliation failed")
            result[f"{b.key}_{mode}_end"] = round(b.balance, 4)
            if mode == "individual":
                result[b.key + "_gap"] = round(MONTHLY * len(groups) - paid[i], 4)
        if mode == "matched":
            result["matched_paid"] = round(paid[0], 4)
            result["matched_spread"] = round(pnl[0] - pnl[1], 4)
    return result


def _path(
    study: Study, history: History, rates: dict[str, Rates], name: str, start: str, groups: list[list[Date]]
) -> tuple[dict[str, Book], dict[str, list[Row]]]:
    market = history.market
    full = start == "full"
    books = {key: Book(market, key, rate, history=history, track=full) for key, rate in rates.items()}
    statements: dict[str, list[Row]] = {k: [] for k in books}
    for days in groups:
        complete = str(days[0])[:7] in market.complete_months
        rows = post_month([*books.values()], days, {}, complete=complete)
        for key, m in zip(books, rows, strict=True):
            study.save(name, start, "hold", key, m)
            statements[key].append(m)
    return books, statements


def _risk_overlap(a: Book, b: Book) -> Row:
    pairs = list(zip(a.weights, b.weights, strict=True))
    overlap = fmean(sum(min(v, y.get(c, 0)) for c, v in x.items()) for x, y in pairs)
    return {
        "mean_shared_weight": overlap,
        "mean_exposure_gap": fmean(sum(x.values()) - sum(y.values()) for x, y in pairs),
        "largest_exposure_gap": max(abs(sum(x.values()) - sum(y.values())) for x, y in pairs),
        "same_index_overlap": None,
        "risk_matched": None,
    }


def _continuous(
    study: Study,
    name: str,
    rates: dict[str, Rates],
    books: dict[str, Book],
    statements: dict[str, list[Row]],
    rolling: list[Row],
    entries: list[Expense],
    receipt: tuple[str, str, str, Path] | None,
) -> Row:
    stats = {k: b.stats(statements[k]) for k, b in books.items()}
    for k, b in books.items():
        study.tables["daily"].extend({"cost": name, "book": k, **r} for r in b.daily)
        study.tables["checks"].extend({"cost": name, "book": k, **r} for r in b.checks)
    months = paired(statements["Mr"], statements["L"])
    external = allocate(entries, "Mr", "L", months, books["L"].daily)
    study.tables["expenses"].extend({"cost": name, **i} for i in external["entries"])
    for m, actual in zip(months, external["months"], strict=True):
        study.tables["review"].append({"cost": name, **m, **actual})
    economics = scenarios(months, rolling)
    study.tables["scenarios"].extend({"cost": name, **v} for v in economics["cases"])
    if receipt and receipt[0] == name:
        _, key, month, path = receipt
        selected = [s for s in statements[key] if s["month"] == month]
        if len(selected) != 1:
            raise ValueError("unknown statement month")
        check = reconcile(selected[0], path, [str(d) for d in books[key].market.sessions])
        study.report["receipts"] = {"cost": name, "book": key, "month": month, **check}
    return {
        "rates": {k: asdict(v) for k, v in rates.items()},
        "stats": stats,
        "months": months,
        "external": external,
        "economics": economics,
        "rolling": rolling,
        "ledgers": {
            k: [{p: v for p, v in m.items() if p != "attribution"} for m in seq] for k, seq in statements.items()
        },
        "checks": {k: b.checks for k, b in books.items()},
        "overlap": _risk_overlap(books["Mr"], books["L"]),
        "withdrawals": {
            k: {
                "full": sum(r[k + "_gap"] == 0 for r in rolling),
                "preserved": sum(r[k + "_gap"] == 0 and r[k + "_individual_end"] >= INITIAL for r in rolling),
            }
            for k in ("Mr", "L")
        },
        "screen": screen(stats, economics),
    }


def build(
    market: Market,
    *,
    expenses: Path | None = None,
    custom: Rates | None = None,
    receipt: tuple[str, str, str, Path] | None = None,
) -> Study:
    history = History(market)
    first, last = str(market.sessions[0]), str(market.sessions[-1])
    first = first[:7] + "-01" if first[:7] in market.complete_months else first
    cutoff = month_end({"through": last, "complete": last[:7] in market.complete_months})
    entries = parse(expenses, first, cutoff)
    study = Study(
        {
            "format": FORMAT,
            "protocol_sha256": PROTOCOL,
            "manifest": market.manifest,
            "initial": INITIAL,
            "from": str(market.sessions[0]),
            "through": str(market.sessions[-1]),
            "sessions": len(market.sessions),
            "simulation_only": True,
            "promotion_allowed": False,
            "forward_trials_added": 0,
            "status": "paused",
            "actual_net": None,
            "personal_loss_limit": None,
            "receipts": {"status": "unverified"},
            "quotes_verified": False,
            "taxes_verified": False,
            "distributions_settled": False,
            "monthly_target": MONTHLY,
            "names": market.names,
            "costs": {},
        }
    )
    policies = {"standard": (STANDARD, STANDARD), "double": (DOUBLE, DOUBLE), "adverse": (ADVERSE, STANDARD)}
    if custom is not None:
        policies["custom"] = (custom, custom)
    if receipt and (receipt[0] not in policies or receipt[1] not in ("Mr", "Er", "L")):
        raise ValueError("invalid receipt ledger")
    for name, (active, other) in policies.items():
        rates = {"Mr": active, "Er": other, "L": other}
        rolling: list[Row] = []
        for start, groups in windows(market):
            books, statements = _path(study, history, rates, name, start, groups)
            if start == "full":
                study.report["costs"][name] = _continuous(
                    study, name, rates, books, statements, rolling, entries, receipt
                )
                continue
            blocked = any(
                i["kind"] == "rebalance_unfilled" for k in ("Mr", "L") for m in statements[k] for i in m["issues"]
            )
            comparison = amounts(paired(statements["Mr"], statements["L"]))
            draw = _draw(study, history, rates, name, start, groups)
            row = {"start": start, "through": str(groups[-1][-1]), "blocked": blocked, **comparison, **draw}
            if not math.isclose(comparison["spread"], books["Mr"].balance - books["L"].balance, abs_tol=0.0002):
                raise ValueError("unbalanced reset window")
            rolling.append(row)
            study.tables["windows"].append({"cost": name, **row})
    return study
