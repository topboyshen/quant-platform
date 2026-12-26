"""External spending. Never debit an execution cost or change a portfolio here."""

from __future__ import annotations

import calendar
import math
import re
from bisect import bisect_right
from dataclasses import dataclass
from pathlib import Path

from qp.research.personal.ledger import INITIAL
from qp.research.personal.market import Date
from qp.research.personal.receipts import money, records
from qp.research.personal.report import Row

FIELDS = ["id", "day", "kind", "owner", "treatment", "cash", "minutes", "hourly_rate"]
IN_NAV = {"commission", "tax", "spread", "impact", "fund_fee", "slippage", "exchange_fee"}
EXTERNAL = {
    "data",
    "compute",
    "power",
    "storage",
    "inference",
    "maintenance",
    "recovery",
    "review",
    "development",
    "subscription",
}
OWNERS = {"common", "active", "benchmark", "ai"}


@dataclass(frozen=True)
class Expense:
    line: int
    day: str
    kind: str
    owner: str
    treatment: str
    cash: float
    minutes: int
    rate: float | None

    @property
    def time(self) -> float | None:
        if not self.minutes:
            return 0.0
        return self.minutes * self.rate / 60 if self.rate is not None else None


def parse(path: Path | None, start: str, through: str, *, ai: bool = False) -> list[Expense]:
    entries = records(path, FIELDS) if path else []
    out = []
    covered: set[str] = set()
    for index, row in enumerate(entries, 2):
        day, kind, owner, treatment = (row[k] for k in ("day", "kind", "owner", "treatment"))
        if str(Date.fromisoformat(day)) != day or not start <= day <= through:
            raise ValueError("expense outside ledger")
        if kind == "coverage":
            if (
                owner != "all"
                or treatment != "complete"
                or day[:7] in covered
                or any(row[k] for k in ("cash", "minutes", "hourly_rate"))
            ):
                raise ValueError("invalid coverage statement")
            covered.add(day[:7])
            out.append(Expense(index, day, kind, owner, treatment, 0.0, 0, None))
            continue
        if owner not in OWNERS or (owner == "ai" and not ai):
            raise ValueError("out-of-scope owner")
        if kind in IN_NAV:
            if treatment != "embedded" or row["minutes"] != "0" or row["hourly_rate"]:
                raise ValueError("execution or NAV cost already charged")
        elif kind not in EXTERNAL or treatment not in {"outside", "sunk"}:
            raise ValueError("unknown or unsupported cost")
        if not re.fullmatch(r"0|[1-9][0-9]{0,5}", row["minutes"]):
            raise ValueError("invalid minutes")
        minutes = int(row["minutes"])
        cash = money(row["cash"])
        rate = money(row["hourly_rate"]) if row["hourly_rate"] else None
        if not minutes and (rate is not None or not cash):
            raise ValueError("empty entry or unrelated rate")
        out.append(Expense(index, day, kind, owner, treatment, cash, minutes, rate))
    return out


def month_end(month: Row) -> str:
    d = Date.fromisoformat(month["through"])
    if not month["complete"]:
        return str(d)
    return str(d.replace(day=calendar.monthrange(d.year, d.month)[1]))


def _side(owner: str, key: str) -> bool:
    if key not in {"Mr", "L", "G", "A"}:
        raise ValueError("unsupported expense allocation")
    return owner == "common" or owner == ("benchmark" if key == "L" else "active") or (key == "A" and owner == "ai")


def _amount(items: list[Row], key: str) -> float | None:
    if any(i[key] is None for i in items):
        return None
    return math.fsum(i[key] for i in items)


def _aggregate(items: list[Row], complete: bool, profit: float, reference: float, *, monthly: bool) -> Row:
    active = [i for i in items if i["active"]]
    passive = [i for i in items if i["reference"]]
    incremental = [i for i in items if i["active"] != i["reference"]]
    factor = "month_factor" if monthly else "factor"
    cash = math.fsum(i["cash"] for i in active)
    time = _amount(active, "time")
    other = math.fsum(i["cash"] for i in passive)
    other_time = _amount(passive, "time")
    cash_fv = math.fsum(i["cash"] * i[factor] * i["sign"] for i in incremental)
    time_fv = (
        math.fsum(i["time"] * i[factor] * i["sign"] for i in incremental)
        if _amount(incremental, "time") is not None
        else None
    )
    return {
        "coverage_confirmed": complete,
        "listed_cash": cash,
        "listed_time": time,
        "listed_minutes": sum(i["minutes"] for i in active),
        "reference_cash": other,
        "reference_time": other_time,
        "missing_rates": sum(i["time"] is None for i in items),
        "cash_delta_fv": cash_fv if complete else None,
        "time_delta_fv": time_fv if complete else None,
        "cash_profit": profit - cash if complete else None,
        "economic_profit": profit - cash - time if complete and time is not None else None,
        "reference_profit": reference - other - other_time if complete and other_time is not None else None,
        "cash_edge": profit - reference - cash_fv if complete else None,
        "economic_edge": profit - reference - cash_fv - time_fv
        if complete and time_fv is not None and time is not None and other_time is not None
        else None,
    }


def allocate(entries: list[Expense], left: str, right: str, months: list[Row], daily: list[Row]) -> Row:
    """Date every payment at the latest known reference close, including weekends."""
    days = [d["day"] for d in daily]
    marks = [INITIAL, *(d["nav"] for d in daily)]
    if (
        not days
        or days != sorted(set(days))
        or not all(math.isfinite(v) and v > 0 for v in marks)
        or not months
        or months[-1]["through"] != days[-1]
    ):
        raise ValueError("invalid reference marks")
    periods = {m["month"]: m for m in months}
    coverage = set()
    trail = []
    for e in entries:
        if e.day[:7] not in periods:
            raise ValueError("expense outside statement months")
        month = periods[e.day[:7]]
        # An observed next month establishes the preceding calendar cutoff.
        cutoff = month_end(month if e.day[:7] == days[-1][:7] else {**month, "complete": True})
        if e.day > cutoff:
            raise ValueError("expense after monthly cutoff")
        if e.kind == "coverage":
            if e.day != cutoff:
                raise ValueError("incomplete coverage statement")
            coverage.add(e.day[:7])
            continue
        idx = bisect_right(days, e.day)
        active, reference = _side(e.owner, left), _side(e.owner, right)
        if not active and not reference:
            continue
        trail.append(
            {
                "line": e.line,
                "day": e.day,
                "kind": e.kind,
                "owner": e.owner,
                "treatment": e.treatment,
                "cash": e.cash,
                "minutes": e.minutes,
                "rate": e.rate,
                "time": e.time,
                "active": active,
                "reference": reference,
                "sign": int(active) - int(reference),
                "priced_at": days[idx - 1] if idx else "initial",
                "mark": marks[idx],
                "factor": marks[-1] / marks[idx],
                "month_factor": marks[bisect_right(days, month["through"])] / marks[idx],
            }
        )
    outside = [i for i in trail if i["treatment"] == "outside"]
    sunk = [i for i in trail if i["treatment"] == "sunk" and i["active"]]
    summaries = []
    for key, m in periods.items():
        subset = [i for i in outside if i["day"][:7] == key]
        summaries.append(
            {"month": key, **_aggregate(subset, key in coverage, m["active"], m["reference"], monthly=True)}
        )
    total = _aggregate(
        outside,
        coverage == periods.keys(),
        math.fsum(m["active"] for m in months),
        math.fsum(m["reference"] for m in months),
        monthly=False,
    )
    sunk_time = _amount(sunk, "time")
    sunk_cash = math.fsum(i["cash"] for i in sunk)
    return {
        "status": "reported" if total["economic_edge"] is not None else "unknown",
        "covered_months": len(coverage),
        "months": summaries,
        "entries": trail,
        "summary": total,
        "sunk_cash": sunk_cash,
        "sunk_time": sunk_time,
        "including_sunk": total["economic_profit"] - sunk_cash - sunk_time
        if total["economic_profit"] is not None and sunk_time is not None
        else None,
        "broker_verified": False,
        "actual_net": None,
    }
