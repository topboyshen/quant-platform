"""Local comparison with normalized, de-identified cash and fill receipts."""

from __future__ import annotations

import csv
import math
import re
from collections import defaultdict
from decimal import Decimal
from pathlib import Path
from typing import Any

from .market import Date

FIELDS = ["id", "day", "kind", "code", "quantity", "price", "fee", "amount", "settled_on"]


def records(path: Path, fields: list[str]) -> list[dict[str, str]]:
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 2_000_000:
        raise ValueError("expected a small local CSV file")
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f, strict=True)
        if reader.fieldnames != fields:
            raise ValueError("unexpected CSV header; remove personal data")
        seen: set[str] = set()
        rows = []
        for row in reader:
            if None in row or None in row.values():
                raise ValueError("invalid column count")
            key = row["id"]
            if key in seen or not re.fullmatch(r"[A-Za-z0-9_-]{1,48}", key):
                raise ValueError("duplicate or invalid entry id")
            seen.add(key)
            rows.append(row)
    return rows


def money(s: str, digits: int = 2) -> float:
    if not re.fullmatch(rf"[0-9]{{1,10}}(?:\.[0-9]{{1,{digits}}})?", s):
        raise ValueError("invalid money field")
    return float(Decimal(s))


def reconcile(row: dict[str, Any], path: Path | None, sessions: list[str]) -> dict[str, Any]:
    """A match means ledger consistency only, never a certification of a broker or a strategy."""
    if (
        not sessions
        or sessions != sorted(set(sessions))
        or row["through"] not in sessions
        or row["month"] != row["through"][:7]
    ):
        raise ValueError("invalid statement sessions")
    next_day = dict(zip(sessions, sessions[1:], strict=False))
    expected = defaultdict(list)
    actual = defaultdict(list)
    pending = 0
    unmatched = []
    last = ""
    for e in row["events"]:
        if e["day"] not in sessions or e["day"][:7] != row["month"] or not last <= e["day"] <= row["through"]:
            raise ValueError("misordered or off-calendar statement event")
        last = e["day"]
        if e["kind"] not in {"buy", "sell", "withdrawal", "deposit", "rebalance", "conversion", "receivable"}:
            raise ValueError("unknown statement event")
        if e["kind"] in {"buy", "sell", "withdrawal", "deposit"}:
            key = e["day"], e["kind"], e.get("code", ""), e.get("qty", 0)
            fee = e.get("fee", 0)
            price = e.get("price", 0)
            amount = e.get("amount", key[-1] * price + (fee if key[1] == "buy" else -fee))
            if not all(math.isfinite(x) and x >= 0 for x in (price, fee, amount)) or amount == 0:
                raise ValueError("invalid statement amount")
            expected[key].append((price, fee, amount))
    items = records(path, FIELDS) if path else []
    for rec in items:
        day, kind, code = rec["day"], rec["kind"], rec["code"]
        if day not in sessions or day[:7] != row["month"] or day > row["through"]:
            raise ValueError("receipt outside statement sessions")
        settled = rec["settled_on"]
        if not settled:
            pending += 1
        elif settled not in sessions or Date.fromisoformat(settled) < Date.fromisoformat(day):
            raise ValueError("invalid settlement date")
        elif settled > row["through"]:
            pending += 1
        elif (kind in ("withdrawal", "deposit") and settled != day) or (
            kind == "sell" and next_day.get(day) != settled
        ):
            unmatched.append({"date": day, "kind": kind, "reason": "settlement_timing"})
        amount = money(rec["amount"], 4)
        if amount <= 0:
            raise ValueError("amount must be positive")
        if kind in ("deposit", "withdrawal"):
            if any(rec[k] for k in ("code", "price", "quantity", "fee")):
                raise ValueError("unexpected trade fields on cash entry")
            qty = 0
            price = fee = 0.0
        elif kind in ("buy", "sell"):
            if not re.fullmatch(r"[0-9]{6}", code) or not re.fullmatch(r"[1-9][0-9]{0,9}", rec["quantity"]):
                raise ValueError("invalid security or quantity")
            qty = int(rec["quantity"])
            price, fee = money(rec["price"], 8), money(rec["fee"], 4)
            if not price or abs(qty * price + (fee if kind == "buy" else -fee) - amount) > 0.010001:
                raise ValueError("cash amount inconsistent with fill")
        else:
            raise ValueError("unknown receipt type")
        actual[(day, kind, code, qty)].append((price, fee, amount))
    matched = 0
    for key in sorted(expected.keys() | actual.keys()):
        left, right = sorted(expected[key]), sorted(actual[key])
        for i in range(max(len(left), len(right))):
            if i >= len(left):
                reason = "unexpected"
            elif i >= len(right):
                reason = "missing"
            elif any(abs(a - b) > eps for a, b, eps in zip(left[i], right[i], (1e-8, 0.010001, 0.010001), strict=True)):
                reason = "fill_or_fee_difference"
            else:
                matched += 1
                continue
            # Never echo an account identifier, CSV content, or user-provided path.
            unmatched.append({"date": key[0], "kind": key[1], "reason": reason})
    status = "unverified"
    if items:
        status = "mismatch" if unmatched else "pending" if pending else "matched_entries"
    return {
        "status": status,
        "matched": matched,
        "unsettled": pending,
        "differences": unmatched,
        "scope": "fills_and_transfers_only",
        "promotion_allowed": False,
    }
