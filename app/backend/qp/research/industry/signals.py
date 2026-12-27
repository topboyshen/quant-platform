"""Confirm common-pool price and breadth at the close, before looking at any opening."""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

from qp.research.personal.market import Bar, Date, Market
from qp.research.personal.report import Row
from qp.research.trend.signals import BENCH, digest, load, sma

from . import BOOKS, BY_CODE, GROUPS, PROTOCOL
from .members import Stocks
from .panel import Panel


def inputs(root: Path, pin: str, stocks: Stocks) -> tuple[Market, Row]:
    market, classes, source = load(root, pin, history_sessions=255)
    if not (BY_CODE.keys() | {BENCH}) <= classes.keys():
        raise ValueError("incomplete ETF mapping")
    aligned = [d for d in stocks.dates if market.sessions[0] <= d <= market.sessions[-1]]
    if aligned != market.sessions or any(s not in market.names for s in BY_CODE):
        raise ValueError("misaligned stock and ETF dates")
    return market, {
        "snapshot": source["snapshot"],
        "names": {c: market.names[c] for c in sorted(BY_CODE.keys() | {BENCH})},
        "point_in_time": False,
        "weight_proxy": "000985.SH",
        "stock_revision": stocks.manifest["revision"],
        "stock_digest": stocks.pin,
        "etf_digest": market.manifest,
        "companies": len(stocks.prices),
        "publications": [str(d) for d in sorted(stocks.labels)],
        "snapshots": [str(d) for d in sorted(stocks.index)],
    }


def quote(code: str, history: list[dict[str, Bar]], seen: set[str]) -> Row:
    if len(history) != 251:
        raise ValueError("251 sessions required for eligibility")
    bars = [q[code] for q in history if code in q and q[code].volume > 0]
    price = [q[code] for q in history[-61:] if code in q and q[code].volume > 0]
    amount = math.fsum(b.amount for b in bars[-20:]) / 20 if len(bars) == 251 else None
    if code not in history[-1]:
        status = "missing" if code in seen or bars else "not_seen"
    elif not history[-1][code].volume:
        status = "halt"
    elif amount is None:
        status = "history"
    else:
        status = "eligible" if amount >= 5_000_000 else "liquidity"
    ok = len(price) == 61
    return {
        "status": status,
        "valid": len(bars),
        "amount20": amount,
        "close": price[-1].adjusted_close if ok else None,
        "ma60": sma(price) if ok else None,
        "ret60": price[-1].adjusted_close / price[0].adjusted_close - 1 if ok else None,
    }


def confirm(history: list[Row], row: Row) -> Row:
    """A missing observation breaks both five-session tests, including the price control."""
    last = history[-4:] + [row]
    known = len(last) == 5 and all(x["joint"] is not None for x in last)
    prior = history[-1] if history else {}
    previous = prior.get("leader")
    price_days = sum(bool(x["lead"]) for x in last) if known else None
    joint_days = sum(bool(x["joint"]) for x in last) if known else None
    leader = bool(row["joint"] and joint_days >= 3) if joint_days is not None else None
    price = bool(row["lead"] and price_days >= 3) if price_days is not None else None
    if leader is None:
        state = "interrupted" if previous is not None else "unknown"
    elif previous is None:
        state = "first"
    elif leader:
        state = "continue" if previous else "onset"
    else:
        state = "lapse" if previous else "off"
    return {
        **row,
        "price_days": price_days,
        "joint_days": joint_days,
        "price": price,
        "leader": leader,
        "transition": state,
        "streak": prior.get("streak", 0) + 1 if leader else 0,
        "common": known and row["status"] == "eligible",
    }


def ranks(rows: list[Row]) -> dict[str, tuple[str, ...]]:
    common = [r for r in rows if r["common"]]
    by_code = {r["code"]: r for r in common}
    if len(by_code) != len(common):
        raise ValueError("duplicate ETF")
    raw = tuple(sorted(by_code, key=lambda c: (-by_code[c]["ret60"], c)))
    prices = tuple(sorted(raw, key=lambda c: not by_code[c]["price"]))
    leaders = tuple(sorted(prices, key=lambda c: not by_code[c]["leader"]))
    active = tuple(sorted(leaders, key=lambda c: not (by_code[c]["leader"] and by_code[c]["active"])))
    return {"D": leaders, "P": prices, "R": raw, "E": raw, "V": active}


@dataclass(frozen=True)
class Observation:
    day: Date
    rows: dict[str, Row]
    ranked: dict[str, tuple[str, ...]]
    forced: tuple[str, ...]
    record: Row

    def basket(self, key: str) -> tuple[str, ...]:
        if len(self.ranked[key]) < 5:
            return ()
        return self.ranked[key] if key == "E" else self.ranked[key][:3]


def observe(market: Market, panel: Panel) -> list[Observation]:
    days = sorted(market.bars)
    warm = len(days) - len(market.sessions)
    if warm < 255 or days[warm:] != market.sessions or days != sorted(set(days)):
        raise ValueError("need 255 warm-up days in order")
    history: dict[str, list[Row]] = {c: [] for c in BY_CODE}
    seen = {c for d in days[: warm - 5] for c in market.bars[d] if c in BY_CODE}
    signals: list[Observation] = []
    for i in range(warm - 5, len(days)):
        day = days[i]
        prefix = [market.bars[d] for d in days[i - 250 : i + 1]]
        bench = quote(BENCH, prefix, seen)["ret60"]
        rows = {}
        for group, (code, _) in GROUPS.items():
            stock = panel.lookup[day][group]
            if stock["day"] != str(day) or any(stock[k] and stock[k] >= str(day) for k in ("snapshot", "published")):
                raise ValueError("misdated or future industry information")
            q = quote(code, prefix, seen)
            lead = None if q["ret60"] is None or bench is None else q["close"] > q["ma60"] and q["ret60"] > bench
            joint = lead and stock["diffusion"] if lead is not None and stock["diffusion"] is not None else None
            row = dict(
                day=str(day),
                code=code,
                group=group,
                **q,
                benchmark=bench,
                lead=lead,
                diffusion=stock["diffusion"],
                active=stock["active"],
                reason=stock["reason"],
                joint=joint,
                industry_sha256=digest(stock),
            )
            rows[code] = confirm(history[code], row)
            history[code].append(rows[code])
        seen.update(market.bars[day])
        ranked = ranks(list(rows.values()))
        forced = tuple(sorted(c for c, r in rows.items() if r["status"] in {"history", "halt", "liquidity"}))
        record: Row = {
            "day": str(day),
            "ranked": ranked,
            "forced": forced,
            "leaders": [c for c in ranked["D"] if rows[c]["leader"]],
            "rows_sha256": digest(rows),
            "protocol": PROTOCOL,
            "previous": signals[-1].record["seal"] if signals else None,
        }
        record["seal"] = digest(record)
        signals.append(Observation(day, rows, ranked, forced, record))
    return signals


def plan(sig: Observation, execution: Date, scheduled: bool, previous: str | None) -> Row:
    if sig.day >= execution:
        raise ValueError("plan requires an earlier observation")
    reselect = scheduled and len(sig.ranked["D"]) >= 5
    baskets = {k: sig.basket(k) for k in BOOKS} if reselect else {}
    row: Row = {
        "execution": str(execution),
        "signal": str(sig.day),
        "scheduled": scheduled,
        "reselect": reselect,
        "common": len(sig.ranked["D"]),
        "forced": sig.forced,
        "baskets": baskets,
        "evidence": sig.record["seal"],
        "previous": previous,
    }
    row["seal"] = digest(row)
    return row
