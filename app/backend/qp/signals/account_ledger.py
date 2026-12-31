"""Cash-constrained projection of scheduled ETF and stock alerts. No writes or trading.

A source event owns exactly its first allowed attempt, even if it didn't fill.
ETF prices reconcile to the original return before account sizing. Stock fills use dated raw
prices and the leaders study's integer-fen expenses. Both share one cash queue.
"""

from __future__ import annotations

import datetime as dt
import math
from collections import Counter
from decimal import Decimal
from typing import Any
from urllib.parse import quote

from qp.signals import stock_fees
from qp.signals.chain_base import CST
from qp.signals.data_quality import HORIZON
from qp.signals.outcome_core import OutcomeSettings
from qp.signals.return_convention import compute_ledger

Row = dict[str, Any]
SETTINGS = OutcomeSettings()
CAPITAL = Decimal(300_000)
# Policy starts with a new closing decision. Re-reading an earlier trade
# must not evict a holding, change an old charge, or release its cash.
RESERVE_FROM = dt.date(2026, 12, 31)
ETF_LIMIT = CAPITAL - stock_fees.LIMIT
ETF_MAX_POSITIONS = 3
ETF_BUDGET = ETF_LIMIT // ETF_MAX_POSITIONS
SOURCE_BUDGET = Decimal(str(SETTINGS.notional))
COMMISSION = Decimal(str(SETTINGS.commission_rate))
MINIMUM = Decimal(str(SETTINGS.min_commission))
SLIP = Decimal(str(SETTINGS.slippage_rate))
STAMP = Decimal(str(SETTINGS.stamp_duty_rate))

_REASONS = {
    "late_reminder": "信号就绪时已错过首次开盘",
    "awaiting_open": "等待下个交易日开盘",
    "calendar_unknown": "交易日历不完整，暂不能确认成交日期",
    "entry_missing": "缺少可核对的开盘成交记录",
    "entry_conflict": "不同持有期的买入记录互相矛盾",
    "unverified_outcome": "成交或持有期记录无法核实",
    "price_basis_conflict": "报价口径不一致",
    "queue_uncertain": "排队成交情况不明",
    "decision_reference_close_missing": "缺少信号日参考收盘价",
    "limit_up_no_executable_liquidity": "涨停无法买入",
    "suspended_or_no_next_session_bar": "停牌或缺少下一交易日行情",
    "notional_below_one_board_lot": "单笔预算不足一手",
    "entry_bar_invalid": "开盘行情异常，未成交",
    "awaiting_exit": "已模拟买入，等待持有期结束",
    "exit_missing": "已买入，缺少到期卖出记录",
    "limit_down_no_executable_liquidity": "已买入，跌停无法卖出",
    "stock_duplicate": "同一只股票已有持仓或待核实买入，不重复加仓",
    "stock_limit": "个股 9 万元总额度不足一笔完整预算",
    "stock_cash": "可用现金不足个股单笔 3 万元预算",
    "etf_limit": "ETF 剩余额度不足，不能突破 21 万元上限",
    "etf_slots": "ETF 已占满 3 笔，不能再新增",
    "stock_reserve": "须先留足个股剩余额度，ETF 可用现金不足",
}


def _price(value: Any) -> bool:
    return (
        isinstance(value, (int, float, Decimal))
        and not isinstance(value, bool)
        and math.isfinite(value)
        and 0.0001 <= value < 1e14
    )


def _leg(price: Decimal, shares: int, *, sale: bool = False) -> Row:
    fill = price * (1 - SLIP if sale else 1 + SLIP)
    amount = fill * shares
    fee = max(MINIMUM, amount * COMMISSION) + (amount * STAMP if sale else 0)
    return dict(price=price, fill=fill, shares=shares, amount=amount, fee=fee, slippage=shares * price * SLIP)


def _etf_budget(row: Row) -> Decimal:
    return ETF_BUDGET if row["trade_date"] >= RESERVE_FROM else SOURCE_BUDGET


def _purchase(price: Decimal, budget: Decimal) -> Row | None:
    # The order must meet both the minimum fee and the proportional fee.
    cost = price * SETTINGS.lot_size * (1 + SLIP)
    lots = min((budget - MINIMUM) // cost, budget // (cost * (1 + COMMISSION)))
    return _leg(price, int(lots) * SETTINGS.lot_size) if lots >= 1 else None


def _settlement(buy: Row, sell: Row) -> Row:
    gross = (sell["price"] - buy["price"]) * buy["shares"]
    fees = buy["fee"] + sell["fee"]
    slippage = buy["slippage"] + sell["slippage"]
    return dict(sell=sell, gross=gross, fees=fees, slippage=slippage, net=gross - fees - slippage)


def _checked_settlement(buy: Row, close: Decimal, budget: Decimal) -> Row | None:
    canonical = compute_ledger(
        float(buy["price"]),
        float(close),
        notional=float(budget),
        lot_size=SETTINGS.lot_size,
        commission_rate=SETTINGS.commission_rate,
        min_commission=SETTINGS.min_commission,
        slippage_rate=SETTINGS.slippage_rate,
        stamp_duty_rate=SETTINGS.stamp_duty_rate,
    )
    if canonical is None or canonical.shares != buy["shares"]:
        return None
    sell = _leg(close, canonical.shares, sale=True)
    result = _settlement(buy, sell)
    net = result["net"]
    if not math.isclose(canonical.net_return, float(net / budget), abs_tol=1e-12, rel_tol=0):
        return None
    return result


def _round_trip(buy: Row, close: Any, recorded: Any, budget: Decimal) -> Row | None:
    if not _price(close) or recorded is None or not math.isfinite(recorded):
        return None
    # The signal chain still quotes eight-decimal returns on its original
    # notional. Verify those receipts before sizing either side of the
    # account comparison. Whole lots and fees prevent linear rescaling.
    price = Decimal(str(close))
    source_buy = buy if budget == SOURCE_BUDGET else _purchase(buy["price"], SOURCE_BUDGET)
    if source_buy is None:
        return None
    source = _checked_settlement(source_buy, price, SOURCE_BUDGET)
    if source is None or not math.isclose(
        float(recorded), float(source["net"] / SOURCE_BUDGET), abs_tol=5.001e-9, rel_tol=0
    ):
        return None
    return source if budget == SOURCE_BUDGET else _checked_settlement(buy, price, budget)


def _benchmark(raw: Row) -> Row | None:
    if raw["benchmark_code"] != SETTINGS.benchmark_code or not _price(raw["benchmark_entry_open"]):
        return None
    budget = _etf_budget(raw)
    buy = _purchase(Decimal(str(raw["benchmark_entry_open"])), budget)
    if buy is None:
        return None
    result = _round_trip(buy, raw["benchmark_exit_close"], raw["benchmark_return"], budget)
    if result is None:
        return None
    return dict(code=SETTINGS.benchmark_code, buy=buy, sell=result["sell"], net=result["net"])


def _event(raw: Row, first: dt.date) -> Row:
    fields = (
        "code",
        "name",
        "kind",
        "source",
        "reference_basis",
        "trade_date",
        "decision_id",
        "decision_uid",
        "attempt_id",
        "run_id",
        "outcome_uid",
        "revision",
        "horizon",
        "state",
        "entry_date",
        "expected_exit",
    )
    row = {field: raw[field] for field in fields}
    event_id = ":".join(quote(str(row[k]), safe="") for k in ("code", "kind", "source"))
    row.update(
        event_id=event_id,
        first=first,
        reason=_REASONS.get(raw["reason"], "记录待核实"),
        source_reason=raw["reason"],
        cash_before=None,
        cash_after_buy=None,
        cash_after_exit=None,
        reserved=0,
        exit_date=None,
        buy=None,
        sell=None,
        gross=None,
        fees=None,
        slippage=None,
        net=None,
        benchmark=None,
        excess=None,
    )
    if raw.get("asset") == "stock":
        row.update(asset="stock", sector=raw["sector"], rank=raw["rank"], budget=stock_fees.NOTIONAL)
        if raw.get("reason_text"):
            row["reason"] = raw["reason_text"]
    return row


def _stock_block(code: str, cash: Decimal, occupied: dict[str, Decimal]) -> str | None:
    if code in occupied:
        return "stock_duplicate"
    if sum(occupied.values()) + stock_fees.NOTIONAL > stock_fees.LIMIT:
        return "stock_limit"
    if cash < stock_fees.NOTIONAL:
        return "stock_cash"
    return None


def _etf_room(cash: Decimal, etfs: dict[str, Decimal], stock_used: Decimal) -> Decimal:
    if len(etfs) >= ETF_MAX_POSITIONS:
        return Decimal(0)
    # The reserve is earmarked cash, never an expense or a second deposit.
    # A realized loss reduces available cash even with spare ETF capacity.
    return max(Decimal(0), min(ETF_LIMIT - sum(etfs.values()), cash - (stock_fees.LIMIT - stock_used)))


def _etf_block(etfs: dict[str, Decimal], required: Decimal) -> str:
    if len(etfs) >= ETF_MAX_POSITIONS:
        return "etf_slots"
    used = sum(etfs.values())
    return "etf_limit" if used >= ETF_LIMIT or used + required > ETF_LIMIT else "stock_reserve"


def _plan(rows: list[Row], cash: Decimal, occupied: dict[str, Decimal], etfs: dict[str, Decimal]) -> None:
    """Indicative full budgets for upcoming orders. Never post them as fills."""
    provisioned = occupied.copy()
    etfs = etfs.copy()
    for row in rows:
        if row["state"] != "pending":
            continue
        stock = row.get("asset") == "stock"
        budget = stock_fees.NOTIONAL if stock else _etf_budget(row)
        row["planned"] = 0
        if stock:
            if block := _stock_block(row["code"], cash, provisioned):
                row.update(reason=_REASONS[block], source_reason=block)
                continue
            provisioned[row["code"]] = budget
        else:
            if row["trade_date"] >= RESERVE_FROM:
                room = _etf_room(cash, etfs, sum(provisioned.values(), Decimal(0)))
                if room < budget:
                    block = _etf_block(etfs, budget)
                    note = "，开盘按整手含费成本核对" if room else ""
                    row.update(reason=_REASONS[block] + note, source_reason=block)
                    continue
            elif cash < budget:
                row["reason"] = "可用现金不足完整预算，等待开盘核对实际整手成本"
                continue
            etfs[row["event_id"]] = budget
        row["planned"] = budget
        cash -= budget


def _book_open(row: Row, raw: Row, cash: Decimal, occupied: dict[str, Decimal], etfs: dict[str, Decimal]) -> Decimal:
    row["cash_before"] = cash
    stock = row.get("asset") == "stock"
    if stock and (block := _stock_block(row["code"], cash, occupied)):
        row.update(state="unfilled", reason=_REASONS[block], source_reason=block)
        return cash
    if row["state"] == "unfilled":
        return cash
    protected = not stock and row["trade_date"] >= RESERVE_FROM
    room = _etf_room(cash, etfs, sum(occupied.values(), Decimal(0))) if protected else cash
    if protected and not room:
        block = _etf_block(etfs, Decimal(0))
        row.update(state="unfilled", reason=_REASONS[block], source_reason=block)
        return cash
    opening = raw["entry_open"]
    valid = stock_fees.valid_price(opening) if stock else _price(opening)
    if row["state"] in ("holding", "settled") and valid and row["entry_date"]:
        buy = (
            stock_fees.purchase(row["entry_date"], opening)
            if stock
            else _purchase(Decimal(str(opening)), _etf_budget(row))
        )
        if buy is None:
            row.update(state="unfilled", reason=_REASONS["notional_below_one_board_lot"])
            if protected:
                row["source_reason"] = "notional_below_one_board_lot"
            return cash
        due = buy["amount"] + buy["fee"]
        if protected and due > room:
            block = _etf_block(etfs, due)
            row.update(state="unfilled", reason=_REASONS[block], source_reason=block)
            return cash
        if due > cash:
            row.update(state="unfilled", reason="开盘可用现金不足，未缩小订单或借款")
            return cash
        row.update(buy=buy, cash_after_buy=cash - due)
        return cash - due
    # Until a later read can establish entry, isolate the maximum exposure
    # instead of silently spending the same cash again. This isn't a fill.
    if row["state"] != "unknown":
        row.update(state="unknown", reason=_REASONS["entry_missing"])
    row["reserved"] = stock_fees.NOTIONAL if stock else min(room, _etf_budget(row))
    return cash - row["reserved"]


def _book_close(row: Row, raw: Row, cash: Decimal, now: dt.datetime) -> Decimal:
    if row["buy"] is None or row["state"] != "settled":
        return cash
    day = raw["exit_date"]
    if (
        not day
        or day != raw["expected_exit"]
        or day <= row["entry_date"]
        or row["horizon"] != HORIZON
        or dt.datetime.combine(day, dt.time(15), tzinfo=CST) > now
    ):
        row.update(state="holding", reason=_REASONS["exit_missing"])
        return cash
    stock = row.get("asset") == "stock"
    result: Row | None
    if stock:
        if not stock_fees.valid_price(raw.get("exit_close")):
            row.update(state="holding", reason=_REASONS["exit_missing"], source_reason="exit_missing")
            return cash
        sale = stock_fees.leg(day, raw["exit_close"], row["buy"]["shares"], sale=True)
        result = _settlement(row["buy"], sale)
    else:
        result = _round_trip(row["buy"], raw["exit_close"], raw["net_return"], _etf_budget(row))
    if result is None:
        row.update(state="holding", reason="成交价格与记录净收益未核平，暂不结算")
        return cash
    cash += result["sell"]["amount"] - result["sell"]["fee"]
    benchmark = None if stock else _benchmark(raw)
    row.update(
        result,
        exit_date=day,
        cash_after_exit=cash,
        benchmark=benchmark,
        reason="已按到期收盘价模拟卖出" if benchmark or stock else "已结算，同期对照缺失或未核平",
    )
    if benchmark:
        row["excess"] = result["net"] - benchmark["net"]
    return cash


def _summary(rows: list[Row], cash: Decimal, coverage: Row) -> tuple[Row, Row]:
    states = Counter(r["state"] for r in rows)
    counts = {state: states[state] for state in ("repeat", "pending", "holding", "unfilled", "unknown", "settled")}
    counts["new"] = len(rows) - counts["repeat"]
    settled = [r for r in rows if r["state"] == "settled"]
    matched = [r["benchmark"]["net"] for r in settled if r["benchmark"]]
    compared = sum(matched) if matched and len(matched) == len(settled) else None
    totals = {key: sum(r[key] for r in settled) for key in ("net", "fees", "gross", "slippage")}
    opened = [r for r in rows if r["state"] == "holding"]
    cost = sum(r["buy"]["amount"] + r["buy"]["fee"] for r in opened)
    reserve = sum(r["reserved"] for r in rows)
    if cash < 0 or cash + cost + reserve != CAPITAL + totals["net"]:
        raise ValueError("cash and position costs do not reconcile")
    complete = bool(coverage["runs"]) and not (
        coverage["incomplete_runs"]
        or coverage["invalid_sources"]
        or counts["unknown"]
        or len(matched) != sum(r.get("asset") != "stock" for r in settled)
        or any(r["source_reason"] != "awaiting_exit" for r in opened)
        or any(
            r["state"] == "unfilled"
            and r["source_reason"] in ("suspended_or_no_next_session_bar", "entry_bar_invalid", "late_reminder")
            for r in rows
        )
    )
    account = dict(
        totals,
        cash=cash,
        open_cost=cost,
        reserved=reserve,
        matched=len(matched),
        benchmark_net=compared,
        excess=totals["net"] - compared if compared is not None else None,
        complete=complete,
    )
    return counts, account


def build_ledger(source: Row, *, now: dt.datetime) -> Row:
    """Project one shared account as of a single read-only evidence snapshot."""
    if now.utcoffset() is None:
        raise ValueError("now must include a time zone")
    now = now.astimezone(CST)
    rows: list[Row] = []
    first: dict[tuple[str, str, dt.date], dt.date] = {}
    orders: set[int] = set()
    schedule: list[tuple[dt.date, bool, int, Row]] = []
    for raw in sorted(
        source["rows"],
        key=lambda r: (r["trade_date"], r.get("rank", 0), r["code"], r["kind"], r["source"], r["decision_id"]),
    ):
        day = raw["trade_date"]
        key = raw["code"], raw["kind"], raw["source"]
        repeat = key in first
        row = _event(raw, first.setdefault(key, day))
        index = len(rows)
        rows.append(row)
        if repeat:
            row.update(state="repeat", reason="重复提醒，沿用首次事件，不重复交易", entry_date=None, expected_exit=None)
            continue
        if raw["decision_id"] in orders:
            row.update(state="unfilled", reason="同一标的同一次决策已合并为一张订单")
            continue
        orders.add(raw["decision_id"])
        entry = raw["entry_date"]
        if entry and dt.datetime.combine(entry, dt.time(9, 30), tzinfo=CST) > now:
            row.update(state="pending", reason=_REASONS["awaiting_open"])
            continue
        if not entry or entry <= day:
            row.update(state="unknown", reason=_REASONS["calendar_unknown"], entry_date=None)
            entry = day + dt.timedelta(days=1)
            if entry > now.date():
                continue
        schedule.append((entry, False, index, raw))
        if raw["state"] == "settled":
            schedule.append((max(entry, raw["exit_date"] or entry), True, index, raw))
    cash = CAPITAL
    occupied: dict[str, Decimal] = {}
    # Count funded orders, including uncertain entries, separately from their
    # cost. Whole-lot remainders must never create a fourth position.
    etfs: dict[str, Decimal] = {}
    # Open orders precede ALL sales at the same day's close. Ties are resolved
    # by the stable source order above, never by future performance.
    for _, sale, index, raw in sorted(schedule):
        row = rows[index]
        if sale:
            cash = _book_close(row, raw, cash, now)
            if row["sell"]:
                if row.get("asset") == "stock":
                    del occupied[row["code"]]
                else:
                    # Release purchase cost only. Sale P&L belongs to cash.
                    del etfs[row["event_id"]]
        else:
            before = cash
            cash = _book_open(row, raw, cash, occupied, etfs)
            if cash == before:
                continue
            if row.get("asset") == "stock":
                occupied[row["code"]] = before - cash
            else:
                etfs[row["event_id"]] = before - cash
    _plan(rows, cash, occupied, etfs)
    counts, account = _summary(rows, cash, source["coverage"])
    stock_used = sum(
        (
            r["reserved"] + (r["buy"]["amount"] + r["buy"]["fee"] if r["state"] == "holding" else 0)
            for r in rows
            if r.get("asset") == "stock"
        ),
        Decimal(0),
    )
    if stock_used != sum(occupied.values()) or stock_used > stock_fees.LIMIT:
        raise ValueError("stock exposure does not reconcile")
    etf_used = sum(etfs.values(), Decimal(0))
    if etf_used < 0 or etf_used + stock_used != account["open_cost"] + account["reserved"]:
        raise ValueError("ETF and stock costs do not reconcile")
    account.update(
        stock_used=stock_used,
        etf_used=etf_used,
        etf_slots_used=len(etfs),
        stock_available=min(cash, stock_fees.LIMIT - stock_used),
        etf_available=_etf_room(cash, etfs, stock_used),
    )
    rules = {
        name: getattr(SETTINGS, name)
        for name in (
            "commission_rate",
            "min_commission",
            "stamp_duty_rate",
            "slippage_rate",
            "lot_size",
            "benchmark_code",
        )
    }
    rows.sort(key=lambda r: r["trade_date"], reverse=True)
    return dict(
        as_of=now.isoformat(timespec="seconds"),
        coverage=source["coverage"],
        rules=dict(
            rules,
            capital=CAPITAL,
            horizon=HORIZON,
            stock=stock_fees.rules(),
            notional=ETF_BUDGET,
            etf_limit=ETF_LIMIT,
            etf_max_positions=ETF_MAX_POSITIONS,
            reserve_from=RESERVE_FROM,
        ),
        counts=counts,
        account=account,
        rows=rows,
    )
