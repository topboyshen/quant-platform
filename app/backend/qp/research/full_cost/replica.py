"""Replay personal copies of verified attribution decisions, never the original quantities."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import math
import re
from collections import defaultdict
from dataclasses import replace
from pathlib import Path

from qp.market.kline import DailyBar
from qp.research.personal.ledger import INITIAL, post_month
from qp.research.personal.market import CST, Action, Bar, Date, Market
from qp.research.personal.report import Row, encoded
from qp.research.rotation_snapshot import require, unpack
from qp.research.rotation_study import _blend, analyze
from qp.signals.risk import BLOCK_ALL_LEVELS
from qp.signals.rotation_shadow_data import CODES, _digest, parameters
from qp.signals.rotation_shadow_replay import _increase_blocked, _trade

from .account import DOUBLE, STANDARD, Book, Decision, Rates
from .economics import paired
from .expenses import Expense, allocate, parse


def validate_gate(plan: Row) -> frozenset[str]:
    risk = plan.get("risk") or {}
    signal = plan["signal"]
    require(
        risk.get("snapshot_isolation") == "repeatable read"
        and risk.get("used_previous_ok") is False
        and risk.get("status") in {"fresh", "stale", "assessment_pending", "missing"}
        and plan.get("ew_matches_pool") is True
        and plan.get("parameters_sha256") == _digest(parameters())
        and type(plan.get("plan_id")) is int
        and plan["plan_id"] > 0
        and re.fullmatch("[0-9a-f]{64}", plan.get("input_sha256", "")),
        "incomplete risk or plan binding",
    )
    when = dt.datetime.fromisoformat(risk["decided_at"])
    require(
        when.tzinfo and str(when.astimezone(CST).date()) == signal and plan["previous"] < signal, "wrong decision day"
    )
    if risk["status"] in {"fresh", "stale"}:
        observed, created = (dt.datetime.fromisoformat(risk[k]) for k in ("observed_at", "created_at"))
        require(
            observed.tzinfo
            and created.tzinfo
            and max(observed, created) <= when
            and (str(observed.astimezone(CST).date()) == signal) == (risk["status"] == "fresh")
            and risk["level"] in BLOCK_ALL_LEVELS | {"ok", "growth_blocked"}
            and type(risk["observation_id"]) is int
            and risk["observation_id"] > 0,
            "invalid risk snapshot",
        )
    else:
        require(
            all(risk[k] is None for k in ("observed_at", "created_at", "level", "observation_id")), "unsafe fallback"
        )
    blocked = _increase_blocked(risk, set(CODES))
    require(plan["blocked"] == sorted(blocked), "changed increase restrictions")
    return frozenset(blocked)


def action_data(path: Path, pin: str, market: Market) -> Market:
    require(path.is_file() and not path.is_symlink() and path.stat().st_size <= 2_000_000, "unsafe action file")
    raw = path.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == pin, "action digest mismatch")
    source = json.loads(raw)
    require(
        source["input_sha256"] == market.manifest
        and source["sessions"] == list(map(str, market.sessions))
        and source["codes"] == sorted(market.names)
        and source["complete"] is True
        and isinstance(source["events"], list),
        "incomplete action coverage",
    )
    actions: dict[Date, list[Action]] = defaultdict(list)
    seen = set()
    for item in source["events"]:
        day = Date.fromisoformat(item["day"])
        code, kind, value = item["code"], item["kind"], item["value"]
        require(
            day in market.sessions
            and code in market.names
            and kind in ("dividend", "split_or_conversion")
            and type(value) in (int, float)
            and math.isfinite(value)
            and value > 0
            and (day, code, kind) not in seen,
            "invalid action",
        )
        seen.add((day, code, kind))
        actions[day].append(Action(code, kind, value, "external_unverified"))
    return replace(market, actions=dict(actions))


def _market(snapshot: Row, diagnostic: bool) -> tuple[Market, dict[Date, Decision]]:
    rows = unpack(snapshot)["days"]
    signals = {}
    decisions = {}
    bars = {}
    for row in rows[1:]:
        day = Date.fromisoformat(row["day"])
        # analyze() has already applied the source execution-day bar filter.
        bars[day] = {c: Bar(v[0], v[3], v[0], v[3], v[4], 0.0) for c, v in row["prices"].items()}
        if "execution" not in row:
            continue
        ex = row["execution"]
        plan = ex["plan"]
        blocked = validate_gate(plan)
        order, status = _blend(plan, ex.get("seal"))
        require(diagnostic == (status == "historical_unbound"), "wrong diagnostic boundary")
        if not diagnostic:
            seal = unpack(ex["seal"])
            stamped = dt.datetime.fromisoformat(seal["sealed_at"])
            require(stamped.astimezone(CST).date() < day, "post-execution decision")
        signals[day] = (Date.fromisoformat(plan["signal"]), plan["ranked"])
        decisions[day] = Decision(blocked, None if diagnostic else order, status)
    return Market(snapshot["sha256"], {c: c for c in CODES}, list(bars), bars, {}, signals, {}), decisions


def _check_prices(book: Book, rows: list[Row], decisions: dict[Date, Decision], multiple: int) -> None:
    """Independent price-only G/A reconstruction through the registered execution function."""
    cash = INITIAL
    shares: dict[str, int] = {}
    for row, mark in zip(rows[1:], book.daily, strict=True):
        day = Date.fromisoformat(row["day"])
        bars = {c: DailyBar(day, *prices) for c, prices in row["prices"].items()}
        if day in decisions:
            rule = decisions[day]
            order = rule.ai if book.key == "A" else row["execution"]["plan"]["ranked"][:8]
            if not order or len(order) != 8:
                raise ValueError("invalid personal order")
            cash, _, _, _ = _trade(
                cash,
                shares,
                dict.fromkeys(order, 1 / 8),
                bars,
                increase_blocked=set(rule.blocked),
                cost_multiple=multiple,
            )
        require(
            mark["cash"] == cash
            and {c: p[0] for c, p in mark["positions"].items()} == shares
            and abs(mark["nav"] - cash - math.fsum(n * bars[c].close for c, n in shares.items())) < 1e-5,
            "price-only personal ledger mismatch",
        )


def _run(
    market: Market,
    decisions: dict[Date, Decision],
    rates: Rates,
    diagnostic: bool,
    entries: list[Expense],
    price_rows: list[Row] | None,
) -> Row:
    keys = ("G", "L") if diagnostic else ("G", "A", "L")
    books = {k: Book(market, k, rates, decisions=decisions, track=True) for k in keys}
    groups: dict[str, list[Date]] = defaultdict(list)
    for day in market.sessions:
        groups[str(day)[:7]].append(day)
    statements: dict[str, list[Row]] = {k: [] for k in keys}
    for ds in groups.values():
        # No exchange-calendar end attestation in a frozen C13 study.
        rows = post_month([*books.values()], ds, {}, complete=False)
        for k, s in zip(keys, rows, strict=True):
            statements[k].append(s)
    if price_rows:
        for k in ("G", "A"):
            if k in books:
                _check_prices(books[k], price_rows, decisions, 1 if rates == STANDARD else 2)
    outcome = {
        k: {"stats": b.stats(statements[k]), "daily": b.daily, "checks": b.checks, "months": statements[k]}
        for k, b in books.items()
    }
    pairs = [("G", "L")] if diagnostic else [("G", "L"), ("A", "G"), ("A", "L")]
    comparisons = {}
    for left, right in pairs:
        ms = paired(statements[left], statements[right])
        comparisons[left + "-" + right] = {
            "spread": round(books[left].balance - books[right].balance, 4),
            "months": ms,
            "external": allocate(entries, left, right, ms, books[right].daily),
        }
    return {"books": outcome, "comparisons": comparisons}


def replay(
    snapshot: Row,
    expected: Row,
    *,
    diagnostic: bool,
    actions: tuple[Path, str] | None = None,
    expenses: Path | None = None,
) -> Row:
    result = analyze(snapshot, expected["input_sha256"])
    require(encoded(result) == encoded(expected), "original replay drift")
    market, decisions = _market(snapshot, diagnostic)
    rows = unpack(snapshot)["days"]
    entries = parse(expenses, str(market.sessions[0]), str(market.sessions[-1]), ai=not diagnostic)
    assisted = action_data(*actions, market) if actions else None
    runs = {}
    for key, rate in (("standard", STANDARD), ("double", DOUBLE)):
        price = _run(market, decisions, rate, diagnostic, entries, rows)
        adjusted = _run(assisted, decisions, rate, diagnostic, entries, None) if assisted else None
        runs[key] = {"price_only": price, "with_actions": adjusted}
    original = result["standard"]
    fills = [f for p in original["periods"] for f in p["trades"]["G"]["fills"]]
    return {
        "diagnostic": diagnostic,
        "input_sha256": market.manifest,
        "original_result_sha256": hashlib.sha256(encoded(result)).hexdigest(),
        "from": str(market.sessions[0]),
        "through": str(market.sessions[-1]),
        "sessions": len(market.sessions),
        "original_baseline": rows[0]["nav"],
        "original_positions": len(rows[0]["shares"]),
        "original_g_end": rows[-1]["nav"],
        "original_g_fills": len(fills),
        "scaled_nonlots": sum((f["qty"] * 3) % 1000 != 0 for f in fills),
        "personal_initial": INITIAL,
        "personal_positions": 0,
        "original_verified": True,
        "original_valid_periods": result["valid_score_periods"],
        "added_periods": 0,
        "action_sha256": actions[1] if actions else None,
        "dividend_payment_verified": False,
        "promotion_allowed": False,
        "actual_net": None,
        "costs": runs,
    }
