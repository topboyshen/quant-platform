"""Replay all six portfolios on matched dates and retain a reconciled audit trail."""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field

from qp.research.personal.ledger import INITIAL, MONTHLY, post_month
from qp.research.personal.market import Date, Market
from qp.research.personal.report import Row, windows

from .diagnostics import bridge, overhead, paired_interval, screen, summary, windows_summary
from .risk import BOOKS, BUDGET, LOOKBACK, SCALED, Estimate, Portfolio, schedule

PROTOCOL = "d5e54939348c66c42557839f10a7643db9ad7a583b8d3c6debd969aff078ca1b"
FORMAT = "qp.sources.v1"
FEES = ("commission", "slippage", "rounding")
DETAILS = ("attribution", "positions", "events", "issues")


@dataclass
class Study:
    report: Row
    tables: dict[str, list[Row]] = field(default_factory=lambda: defaultdict(list))

    def save(self, cost: int, start: str, mode: str, key: str, month: Row) -> None:
        tags = {"cost": cost, "start": start, "mode": mode, "book": key}
        self.tables["monthly"].append({**tags, **{k: v for k, v in month.items() if k not in DETAILS}})
        for issue in month["issues"]:
            self.tables["issues"].append({**tags, "reason": "", **issue})


def _check(left: float, right: float) -> None:
    if not math.isclose(left, right, abs_tol=0.005, rel_tol=0):
        raise ValueError("unreconciled return attribution")


def _delta(gross: float, m: Row, e: Row, spread: float) -> Row:
    charges = {k: round(m[k] - e[k], 6) for k in FEES}
    _check(gross - charges["commission"] - charges["slippage"] + charges["rounding"], spread)
    return {"gross": round(gross, 6), **{k + "_delta": v for k, v in charges.items()}}


def _months(statements: dict[str, list[Row]]) -> list[Row]:
    months = []
    for block in zip(*(statements[k] for k in BOOKS), strict=True):
        group = dict(zip(BOOKS, block, strict=True))
        m, e = group["Mr"], group["Er"]
        if len({(s["through"], s["complete"]) for s in block}) != 1:
            raise ValueError("misaligned monthly accounts")
        net = {k: s["net"] for k, s in group.items()}
        parts = bridge(net)
        gross = m["gross_ex_dividend"] + m["dividend"] - e["gross_ex_dividend"] - e["dividend"]
        months.append(
            {
                "month": m["month"],
                "through": m["through"],
                "complete": m["complete"],
                "m_end": m["ending"],
                "e_end": e["ending"],
                "m_factor": m["ending"] / m["opening"],
                "e_factor": e["ending"] / e["opening"],
                **net,
                **parts,
                **_delta(gross, m, e, parts["spread"]),
            }
        )
    return months


def _period(books: dict[str, Portfolio], indices: range) -> Row:
    """Attribute gross P&L of identical trading sessions, including receivables once."""
    result = {}
    gross: dict[str, dict[str, float]] = {}
    for k, book in books.items():
        daily = book.daily
        costs = {key: round(math.fsum(daily[i][key] for i in indices), 6) for key in FEES}
        net = round(math.fsum(daily[i]["pnl"] for i in indices), 6)
        amounts: dict[str, list[float]] = defaultdict(list)
        for i in indices:
            for code, value in book.contributions[i].items():
                amounts[code].append(value)
        gross[k] = {c: round(math.fsum(values), 6) for c, values in amounts.items()}
        total = math.fsum(gross[k].values())
        _check(total - costs["commission"] - costs["slippage"] + costs["rounding"], net)
        result[k] = {"net": net, "gross": round(total, 6), **costs}
    securities = []
    for code in sorted(books["Mr"].market.names):
        pnl = {k: gross[k].get(code, 0.0) for k in BOOKS}
        securities.append({"code": code, **pnl, **bridge(pnl)})
    parts = bridge({k: row["net"] for k, row in result.items()})
    costs = _delta(math.fsum(s["spread"] for s in securities), result["Mr"], result["Er"], parts["spread"])
    return {"books": result, "securities": securities, **parts, **costs}


def _continuous(books: dict[str, Portfolio], statements: dict[str, list[Row]]) -> Row:
    stats = {k: summary(book, statements[k]) for k, book in books.items()}
    days = [r["day"] for r in books["Mr"].daily]
    whole = _period(books, range(len(days)))
    months = _months(statements)
    for k in BOOKS:
        _check(whole["books"][k]["net"], stats[k]["net"])
    for k in ("spread", "selection", "sizing", "uncapped", "gross"):
        _check(math.fsum(m[k] for m in months), whole[k])
    drawdowns = {}
    for k in ("M", "Mr", "Er"):
        peak, trough = stats[k]["peak"], stats[k]["trough"]
        if not trough:
            continue
        begin = 0 if peak == "initial" else days.index(peak) + 1
        end = days.index(trough) + 1
        loss = _period(books, range(begin, end))
        _check(-loss["books"][k]["net"], stats[k]["drop"])
        drawdowns[k] = {"peak": peak, "trough": trough, "first": days[begin], **loss}
    return {
        "continuous": stats,
        "months": months,
        "total": whole,
        "drawdowns": drawdowns,
        "interval": paired_interval(months),
        "expenses": overhead(stats, months),
    }


def _withdraw(
    study: Study, market: Market, plans: dict[Date, Estimate], cost: int, start: str, groups: list[list[Date]]
) -> Row:
    result: Row = {}
    for mode in ("draw", "matched"):
        pair = [Portfolio(market, plans, k, cost, True) for k in SCALED]
        paid = [0.0, 0.0]
        net = [0.0, 0.0]
        for ds in groups:
            if mode == "matched":
                rows = post_month([*pair], ds, {}, complete=True)
                if rows[0]["paid"] != rows[1]["paid"]:
                    raise ValueError("unequal external payments")
            else:
                rows = [a.run_month(ds, {}) for a in pair]
            for i, row in enumerate(rows):
                study.save(cost, start, mode, pair[i].key, row)
                paid[i] += row["paid"]
                net[i] += row["net"]
        for i, key in enumerate(("m", "e")):
            _check(net[i], pair[i].balance + paid[i] - INITIAL)
            result[f"{key}_end_{mode}"] = round(pair[i].balance, 4)
            if mode == "draw":
                result[f"{key}_gap"] = round(MONTHLY * len(groups) - paid[i], 4)
        if mode == "matched":
            result["matched_paid"] = round(paid[0], 4)
            result["draw_spread"] = round(net[0] - net[1], 4)
    return result


def _scenario(study: Study, market: Market, plans: dict[Date, Estimate], cost: int) -> Row:
    rolling = []
    for start, groups in windows(market):
        full = start == "full"
        books = {k: Portfolio(market, plans, k, cost, track=full) for k in BOOKS}
        statements: dict[str, list[Row]] = {k: [] for k in BOOKS}
        for ds in groups:
            complete = str(ds[0])[:7] in market.complete_months
            rows = post_month([*books.values()], ds, {}, complete=complete)
            for k, month in zip(BOOKS, rows, strict=True):
                study.save(cost, start, "hold", k, month)
                statements[k].append(month)
        if not full:
            blocked = any(i["kind"] == "rebalance_unfilled" for k in SCALED for m in statements[k] for i in m["issues"])
            values = {k: round(book.balance - INITIAL, 4) for k, book in books.items()}
            draw = _withdraw(study, market, plans, cost, start, groups)
            row = {
                "start": start,
                "through": str(groups[-1][-1]),
                "blocked": blocked,
                **values,
                **bridge(values),
                **draw,
            }
            rolling.append(row)
            study.tables["windows"].append({"cost": cost, **row})
            continue
        for account in books.values():
            study.tables["daily"].extend({"cost": cost, **r} for r in account.daily)
            study.tables["fills"].extend({"cost": cost, **r} for r in account.orders)
        detail = _continuous(books, statements)
        for period, report in {"total": detail["total"], **detail["drawdowns"]}.items():
            study.tables["contributions"].extend({"cost": cost, "period": period, **r} for r in report["securities"])
        aggregate = windows_summary(rolling)
        checks = screen(detail["continuous"], aggregate, detail["interval"])
        return {**detail, "rolling": rolling, "windows": aggregate, "screen": checks}
    raise ValueError("missing continuous history")


def build(market: Market) -> Study:
    if len(market.complete_months) < 12:
        raise ValueError("need twelve complete months")
    plans = schedule(market)
    result = Study(
        {
            "format": FORMAT,
            "manifest": market.manifest,
            "protocol_sha256": PROTOCOL,
            "simulation_only": True,
            "promotion_allowed": False,
            "history_only": True,
            "forward_trials_added": 0,
            "initial": INITIAL,
            "monthly_target": MONTHLY,
            "personal_loss_limit": None,
            "budget": BUDGET,
            "lookback": LOOKBACK,
            "names": market.names,
            "from": str(market.sessions[0]),
            "through": str(market.sessions[-1]),
            "signal": str(plans[market.sessions[0]].signal),
            "sessions": len(market.sessions),
        }
    )
    for day, plan in plans.items():
        result.tables["signals"].append(
            {
                "execution": str(day),
                "signal": str(plan.signal),
                "ranked": " ".join(market.signals[day][1]),
                "momentum_vol": plan.momentum,
                "equal_vol": plan.equal,
                **{k: plan.scale(k) for k in BOOKS},
            }
        )
    cases = {str(c): _scenario(result, market, plans, c) for c in (1, 2)}
    result.report["costs"] = cases
    result.report["status"] = (
        "pause_candidate"
        if any(c["screen"]["stop"] for c in cases.values())
        else "insufficient"
        if any(c["screen"]["too_few_years"] for c in cases.values())
        else "research_only"
    )
    return result
