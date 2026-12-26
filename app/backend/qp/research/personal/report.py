"""Compile immutable statements and auditable cash/return bridges."""

from __future__ import annotations

import csv
import gzip
import hashlib
import json
import math
from collections import defaultdict
from collections.abc import Iterator
from pathlib import Path
from statistics import median
from typing import Any

from .ledger import INITIAL, INTERVAL, MONTHLY, Account, Scenario, post_month
from .market import Date, Market

FORMAT = "qp.personal.v1"
Row = dict[str, Any]


def encoded(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")).encode()


def read_deposits(path: Path | None, market: Market) -> dict[Date, float]:
    if path is None:
        return {}
    # Identifiers are only for duplicate detection. They never leave the reader.
    from .receipts import money, records

    result: dict[Date, float] = defaultdict(float)
    for row in records(path, ["id", "day", "amount"]):
        day = Date.fromisoformat(row["day"])
        amount = money(row["amount"])
        if str(day) != row["day"] or day not in market.sessions or amount <= 0:
            raise ValueError("invalid deposit or settlement date")
        result[day] = round(result[day] + amount, 2)
    return dict(result)


def windows(market: Market) -> Iterator[tuple[str, list[list[Date]]]]:
    months = list(market.complete_months.items())
    for i in range(len(months) - 11):
        yield months[i][0], [days for _, days in months[i : i + 12]]
    all_months: dict[str, list[Date]] = defaultdict(list)
    for day in market.sessions:
        all_months[str(day)[:7]].append(day)
    yield "full", list(all_months.values())


def case_key(start: str, basis: str, cost: int, withdraw: bool) -> str:
    return f"{start}/{basis}/{cost}/{'draw' if withdraw else 'hold'}"


def account_rows(market: Market, days: list[list[Date]], scenario: Scenario, deposits: dict[Date, float]) -> list[Row]:
    account = Account(market, scenario)
    result = []
    for ds in days:
        row = account.run_month(ds, deposits, complete=str(ds[0])[:7] in market.complete_months)
        if scenario.strategy != "c13":
            # Benchmarks are aggregate comparators. The user's C13 book retains every fill.
            for name in ("positions", "events", "attribution"):
                del row[name]
        result.append(row)
    return result


def add_comparison(
    books: dict[str, list[Row]],
    market: Market,
    groups: list[list[Date]],
    cost: int,
    basis: str,
    deposits: dict[Date, float],
) -> None:
    """Reuse identical cash flows, otherwise replay synchronized transfers from inception."""
    paired = books
    if any(len({r["paid"] for r in month}) != 1 for month in zip(*books.values(), strict=True)):
        accounts = [Account(market, Scenario(strategy, cost, True, basis)) for strategy in books]
        paired = {strategy: [] for strategy in books}
        for ds in groups:
            statements = post_month(accounts, ds, deposits, complete=str(ds[0])[:7] in market.complete_months)
            for strategy, row in zip(books, statements, strict=True):
                paired[strategy].append(row)
    for strategy, rows in books.items():
        for actual, matched in zip(rows, paired[strategy], strict=True):
            for field in ("net", "paid", "ending", "commission", "slippage", "drawdown"):
                actual["paired_" + field] = matched[field]


def _total(rows: list[Row], field: str) -> float:
    return round(math.fsum(r[field] for r in rows), 4)


def totals(rows: list[Row]) -> Row:
    paid, end, deposit = _total(rows, "paid"), rows[-1]["ending"], _total(rows, "deposit")
    net = round(end - INITIAL + paid - deposit, 4)
    if abs(net - _total(rows, "net")) > 0.01:
        raise ValueError("annual account does not reconcile")
    gap = _total(rows, "gap")
    return {
        "paid": paid,
        "missed": gap,
        "end": end,
        "net": net,
        "deposits": deposit,
        "first_shortfall": next((r["month"] for r in rows if r["gap"] > 0), None),
        "combined_gap": round(max(0.0, gap + INITIAL + deposit - end), 4),
        "full_payments": sum(r["paid"] == MONTHLY for r in rows),
        "max_drawdown": rows[-1]["drawdown"],
        "rebalance_gaps": any(i["kind"] == "rebalance_unfilled" for r in rows for i in r["issues"]),
        "missing_quote": any(
            i["kind"] == "rebalance_unfilled" and i["reason"] == "missing" for r in rows for i in r["issues"]
        ),
        "paired_net": _total(rows, "paired_net"),
        "paired_paid": _total(rows, "paired_paid"),
        "paired_end": rows[-1]["paired_ending"],
        "fees": _total(rows, "commission"),
        "slippage": _total(rows, "slippage"),
    }


def summarize(cases: dict[str, dict[str, list[Row]]], starts: list[str]) -> Row:
    output: Row = {}
    for basis in ("raw", "legacy"):
        for cost in (1, 2):
            for strategy in INTERVAL:
                totals_by_start = {s: totals(cases[case_key(s, basis, cost, True)][strategy]) for s in starts}
                ordered = sorted(starts, key=lambda s: totals_by_start[s]["combined_gap"])
                results = list(totals_by_start.values())
                clean = [r for r in results if not r["rebalance_gaps"]]
                quotes = [r for r in results if not r["missing_quote"]]
                output[f"{basis}/{cost}/{strategy}"] = {
                    "windows": len(starts),
                    "all_paid": sum(r["missed"] == 0 for r in results),
                    "preserved": sum(r["missed"] == 0 and r["combined_gap"] == 0 for r in results),
                    "median_payments": median(r["full_payments"] for r in results),
                    "median_gap": median(r["missed"] for r in results),
                    "median_combined": median(r["combined_gap"] for r in results),
                    "middle": ordered[len(ordered) // 2],
                    "rebalance_gaps": [s for s in starts if totals_by_start[s]["rebalance_gaps"]],
                    "missing_quotes": [s for s in starts if totals_by_start[s]["missing_quote"]],
                    "without_missing_quotes": {
                        "windows": len(quotes),
                        "all_paid": sum(r["missed"] == 0 for r in quotes),
                        "preserved": sum(r["missed"] == 0 and r["combined_gap"] == 0 for r in quotes),
                        "median_gap": median(r["missed"] for r in quotes) if quotes else None,
                    },
                    "without_rebalance_gaps": {
                        "windows": len(clean),
                        "all_paid": sum(r["missed"] == 0 for r in clean),
                        "median_gap": median(r["missed"] for r in clean) if clean else None,
                    },
                }
    return output


def build(market: Market, deposits: dict[Date, float]) -> Row:
    cases = {}
    starts = []
    for start, groups in windows(market):
        if start != "full":
            starts.append(start)
        for cost in (1, 2):
            for withdraw in (False, True):
                for basis in ("raw", "legacy"):
                    key = case_key(start, basis, cost, withdraw)
                    cases[key] = {
                        s: account_rows(market, groups, Scenario(s, cost, withdraw, basis), deposits) for s in INTERVAL
                    }
                    add_comparison(cases[key], market, groups, cost, basis, deposits)
    return {
        "format": FORMAT,
        "initial": INITIAL,
        "monthly_target": MONTHLY,
        "simulation_only": True,
        "broker": "unverified",
        "promotion_allowed": False,
        "manifest": market.manifest,
        "from": str(market.sessions[0]),
        "through": str(market.sessions[-1]),
        "names": market.names,
        "sessions": [str(day) for day in market.sessions],
        "starts": starts,
        "summary": summarize(cases, starts),
        "cases": cases,
    }


def difference(raw: Row, old: Row) -> Row:
    """Explain the change in net P&L and balance, including cash-flow timing."""

    def delta(name: str) -> float:
        return raw[name] - old[name]

    gross = delta("gross_ex_dividend")
    net = gross + delta("dividend") - delta("commission") - delta("slippage") + delta("rounding")
    if abs(net - delta("net")) > 0.0004 or abs(delta("opening") + net - delta("paid") - delta("ending")) > 0.0005:
        raise ValueError("unreconciled difference between price bases")
    return {
        "opening_delta": round(delta("opening"), 4),
        "gross_ex_dividend_delta": round(gross, 6),
        "dividend": raw["dividend"],
        "commission_delta": round(delta("commission"), 4),
        "slippage_delta": round(delta("slippage"), 4),
        "rounding_delta": round(delta("rounding"), 6),
        "net_delta": round(delta("net"), 4),
        "paid_delta": round(delta("paid"), 4),
        "closing_delta": round(delta("ending"), 4),
    }


def _rows(data: Row, kind: str) -> Iterator[Row]:
    cases = data["cases"]
    for key, books in cases.items():
        start, basis, cost, mode = key.split("/")
        for strategy, rows in books.items():
            fields = {"start": start, "basis": basis, "cost": cost, "mode": mode, "strategy": strategy}
            if kind == "windows":
                yield fields | totals(rows)
            elif kind == "bridge":
                if basis == "legacy":
                    continue
                old = cases[key.replace("/raw/", "/legacy/")][strategy]
                for r, prior in zip(rows, old, strict=True):
                    yield fields | {"month": r["month"]} | difference(r, prior)
            else:
                for i, r in enumerate(rows):
                    values = {k: v for k, v in r.items() if k not in ("events", "issues", "positions", "attribution")}
                    for other in ("ew20", "ew60"):
                        values["paired_vs_" + other] = round(r["paired_net"] - books[other][i]["paired_net"], 4)
                    values["issues"] = "|".join(sorted({e["kind"] for e in r["issues"]}))
                    yield fields | values


def write_report(data: Row, output: Path) -> str:
    """Refuse overwrite, publishing the checksum inventory last."""
    output.mkdir(mode=0o700, exist_ok=False)
    payload = gzip.compress(encoded(data), compresslevel=5, mtime=0)
    digest = hashlib.sha256(payload).hexdigest()
    name = f"personal-{digest}.json.gz"
    (output / name).write_bytes(payload)
    meta = {k: v for k, v in data.items() if k not in ("cases", "names")}
    (output / "summary.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    for kind in ("windows", "monthly", "bridge"):
        with (output / f"{kind}.csv").open("x", newline="", encoding="utf-8-sig") as file:
            rows = _rows(data, kind)
            first = next(rows)
            writer = csv.DictWriter(file, fieldnames=list(first))
            writer.writeheader()
            writer.writerow(first)
            writer.writerows(rows)
    inventory = "".join(f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}\n" for p in sorted(output.iterdir()))
    (output / "SHA256SUMS").write_text(inventory, encoding="ascii")
    return name
