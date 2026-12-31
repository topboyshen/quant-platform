"""On-demand marks and reminders. No writes, inferred trades or account mutations."""

from __future__ import annotations

import datetime as dt
import logging
from collections import defaultdict
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from qp.signals import stock_fees
from qp.signals.account_ledger import _leg, build_ledger
from qp.signals.chain_base import CST
from qp.signals.ledger_source import read_ledger_source
from qp.signals.stock_source import stock_inputs, stock_marks
from qp.signals.valuation_source import read_valuation_source

Row = dict[str, Any]
ZERO = Decimal(0)
log = logging.getLogger(__name__)


def account_inputs(db: Session, now: dt.datetime) -> tuple[Row, Row | None]:
    """Use the same repeatable-read snapshot for orders, marks and calendar."""
    valid: set[int] = set()
    source = read_ledger_source(db, now=now, valid_run_ids=valid)
    feed, pages, runs = stock_inputs(db, now, valid, source)
    ledger = build_ledger(source, now=now)
    ledger["stock_feed"] = feed
    try:
        window = read_valuation_source(db, ledger, now=now, valid_run_ids=valid)
        window["stock_waiting"] = feed["state"] == "waiting"
        window["closes"].update(stock_marks(ledger, window["sessions"], pages, runs))
    except SQLAlchemyError:
        # All ledger fields are detached scalars. A price source failure must
        # not prevent inspecting existing payments or the independent brief.
        log.warning("Account valuation source unavailable")
        return ledger, None
    return ledger, window


def _at(day: dt.date, hour: int, minute: int = 0) -> dt.datetime:
    return dt.datetime.combine(day, dt.time(hour, minute), tzinfo=CST)


def _stamp(at: dt.datetime | None) -> str | None:
    return at.isoformat(timespec="seconds") if at else None


def phase(window: Row, now: dt.datetime) -> str:
    if window["today_state"] == "unknown":
        return "calendar_unknown"
    t = now.astimezone(CST).time()
    if window["today_state"] != "open" or t >= dt.time(15):
        return "closed"
    if t < dt.time(9, 30):
        return "preopen"
    return "lunch" if dt.time(11, 30) <= t < dt.time(13) else "trading"


def _refresh(window: Row, now: dt.datetime, *, first: bool, missing: bool) -> dt.datetime | None:
    day = now.date()
    match phase(window, now):
        case "trading":
            end = _at(day, 11, 30) if now.hour < 12 else _at(day, 15)
            return now if first else min(now + dt.timedelta(minutes=1), end)
        case "preopen":
            return _at(day, 9, 30)
        case "lunch":
            return _at(day, 13)
        case "calendar_unknown":
            return now + dt.timedelta(minutes=5)
    # A new EOD batch and short-horizon receipts may arrive after 15:00.
    # Only refresh this view. This never triggers data collection.
    if window["today_state"] == "open" and now.time() < dt.time(17, 55):
        return now + dt.timedelta(minutes=1 if missing else 5)
    # The evening stock archive can arrive after the ETF closing jobs.
    if window.get("stock_waiting") and window["today_state"] == "open" and now.time() < dt.time(23, 40):
        if now.time() < dt.time(23, 25):
            return _at(day, 23, 26)
        return min(now + dt.timedelta(minutes=2), _at(day, 23, 40))
    # Advance dated reminders at midnight, including across weekends.
    return _at(day + dt.timedelta(days=1), 0)


def _alert(row: Row, window: Row, now: dt.datetime, horizon: int) -> Row:
    due = row["expected_exit"]
    today = now.date()

    def alert(key: str, message: str, remaining: int | None = None) -> Row:
        return dict(alert=key, message=message, remaining=remaining)

    if row["source_reason"] == "limit_down_no_executable_liquidity":
        return alert("blocked", "到期跌停未能卖出，仍计持仓，需核对后续记录", 0)
    if not due or due <= row["entry_date"]:
        return alert("unknown", "退出日期缺失或冲突，请核对原始记录")
    if row["source_reason"] not in ("awaiting_exit", "exit_missing"):
        return alert("review", "退出结果未核平，暂保留持仓")
    if due < today:
        return alert("overdue", "已过计划退出日，尚无可确认的卖出，请核对", 0)
    if (
        window["today_state"] == "unknown"
        or due not in window["open_days"]
        or row["entry_date"] not in window["open_days"]
        or any(row["entry_date"] <= d <= due for d in window["gaps"])
        or sum(row["entry_date"] <= d <= due for d in window["open_days"]) != horizon
    ):
        return alert("unknown", "交易日历不完整或计划日期不符，剩余天数待核对")
    if due == today:
        if now >= _at(today, 15):
            return alert("awaiting_receipt", "今日已收盘，等待核对退出回执", 0)
        return alert("today", "计划今天收盘退出，请留意成交情况", 0)
    if row["source_reason"] == "exit_missing":
        return alert("review", "退出记录异常，请核对原始依据")
    remaining = sum(today < d <= due for d in window["open_days"])
    if remaining == 1:
        return alert("next_session", "计划下一个交易日收盘退出", 1)
    return alert("planned", f"距计划退出还有 {remaining} 个交易日", remaining)


def _mark(row: Row, window: Row, day: dt.date | None) -> Row | None:
    if not day or day < row["entry_date"]:
        return None
    item = window["closes"].get((day, row["code"]))
    if not item or item["basis"] != row["reference_basis"]:
        return None
    if row.get("asset") == "stock" and not stock_fees.valid_price(item["price"]):
        return None
    return item


def _quotes(held: list[Row], window: Row, now: dt.datetime, quotes: Row) -> dt.datetime | None:
    """Accept one complete live batch only. Check the preceding price on
    the precision of the stored evidence before mixing raw and adjusted data.
    """
    end = _at(now.date(), 11, 30) if now.hour < 12 else _at(now.date(), 15)
    for row in held:
        quote = quotes.get(row["code"])
        anchor = window["closes"].get((window["previous_session"], row["code"]))
        if not quote or not anchor or anchor["basis"] != row["reference_basis"]:
            return None
        at = quote["at"]
        if (
            at > now
            or at.date() != now.date()
            or phase(window, at) != "trading"
            or (at.hour < 12) != (now.hour < 12)
            or at + dt.timedelta(seconds=120) <= now
        ):
            return None
        end = min(end, at + dt.timedelta(seconds=120))
        previous = anchor["price"]
        cents = Decimal("0.01")
        quantum = cents if not anchor["outcome_uid"] and previous == previous.quantize(cents) else Decimal("0.0001")
        if quote["previous_close"].quantize(quantum, rounding=ROUND_HALF_UP) != previous:
            return None
    return end if held else None


def _unrealized(row: Row, price: Decimal) -> Decimal:
    buy = row["buy"]
    return price * buy["shares"] - buy["amount"] - buy["fee"]


def _position(row: Row, window: Row, now: dt.datetime, quote: Row | None, horizon: int) -> Row:
    out = dict(
        event_id=row["event_id"],
        **_alert(row, window, now, horizon),
        price=None,
        value=None,
        floating=None,
        liquidation_pnl=None,
        source=None,
        at=None,
        run_id=None,
        outcome_uid=None,
    )
    if quote:
        price = quote["price"]
        out.update(source="tencent", at=_stamp(quote["at"]))
    else:
        day = window["latest_close"]
        mark = _mark(row, window, day)
        if not mark:
            return out
        price = mark["price"]
        out.update(source="eod", at=_stamp(_at(day, 15)), run_id=mark["run_id"], outcome_uid=mark["outcome_uid"])
    shares = row["buy"]["shares"]
    floating = _unrealized(row, price)
    if row.get("asset") == "stock":
        hypothetical = stock_fees.leg(window["latest_close"], price, shares, sale=True)
    else:
        hypothetical = _leg(price, shares, sale=True)
    out.update(
        price=price,
        value=shares * price,
        floating=floating,
        liquidation_pnl=floating - hypothetical["slippage"] - hypothetical["fee"],
    )
    return out


def _series(ledger: Row, window: Row, *, now: dt.datetime, uncertain: bool) -> list[Row]:
    """Daily closing equity from dated legs. Never carry a price through a gap.

    Replay actual funded entries and dated settlements, including positions
    already closed at this cutoff. A sale replaces its mark at that close.
    """
    buys: dict[dt.date, list[Row]] = defaultdict(list)
    sales: dict[dt.date, list[Row]] = defaultdict(list)
    for row in ledger["rows"]:
        if row["buy"]:
            buys[row["entry_date"]].append(row)
        if row["sell"]:
            sales[row["exit_date"]].append(row)
    if not buys:
        return []
    dates = set(window["sessions"])
    through = now.date() if now.time() >= dt.time(15) else now.date() - dt.timedelta(days=1)
    gaps = {d for d in window["gaps"] if min(buys) <= d <= through}
    gaps.update(d for d in buys.keys() | sales.keys() if d <= through and d not in dates)
    realized = ledger["rules"]["capital"]
    active: dict[str, Row] = {}
    points = []
    for day in sorted(dates | gaps):
        for row in buys[day]:
            active[row["event_id"]] = row
        for row in sales[day]:
            realized += row["net"]
            active.pop(row["event_id"], None)
        equity: Decimal | None = None
        if not uncertain and day not in gaps:
            equity = realized
            for row in active.values():
                mark = _mark(row, window, day)
                if not mark:
                    equity = None
                    break
                equity += _unrealized(row, mark["price"])
        points.append({"day": day, "equity": equity})
    return points


def _drawdowns(
    capital: Decimal, series: list[Row], day: dt.date | None, equity: Decimal | None
) -> tuple[Row | None, Row | None]:
    peak = capital
    peak_day = None
    worst: Row | None = None

    def point(stamp: dt.date, value: Decimal) -> Row:
        nonlocal peak, peak_day
        if value > peak:
            peak, peak_day = value, stamp
        loss = peak - value
        return dict(peak=peak, peak_day=peak_day, trough=value, trough_day=stamp, amount=loss, ratio=loss / peak)

    for item in series:
        if item["equity"] is None:
            return None, None
        dd = point(item["day"], item["equity"])
        if not worst or dd["ratio"] > worst["ratio"]:
            worst = dd
    current = point(day, equity) if day and equity is not None else None
    return current, worst


def value_account(ledger: Row, window: Row, *, now: dt.datetime, quotes: Row | None = None) -> Row:
    if now.utcoffset() is None:
        raise ValueError("valuation cutoff must include timezone")
    now = now.astimezone(CST)
    if _stamp(now) != ledger["as_of"]:
        raise ValueError("ledger and prices require the same cutoff")
    state = phase(window, now)
    held = [r for r in ledger["rows"] if r["state"] == "holding"]
    issues = []
    has_stocks = any(r.get("asset") == "stock" for r in held)
    expiry = _quotes(held, window, now, quotes) if state == "trading" and quotes and not has_stocks else None
    if has_stocks and state == "trading":
        issues.append("持有个股时，全账户统一按同一交易日的收盘价估值，盘中不混用 ETF 实时报价。")
    elif state == "trading" and not expiry and held:
        issues.append("盘中报价未就绪、已失效或昨收不匹配，暂按上个交易日收盘参考。")
    elif state == "lunch" and held:
        issues.append("午间休市，暂按上个交易日收盘参考，下午开盘后刷新。")
    elif state == "calendar_unknown":
        issues.append("当日交易日历未确认，无法确定最新估值时点。")
    day = now.date() if expiry else window["latest_close"]
    positions = [
        _position(row, window, now, quotes[row["code"]] if expiry and quotes else None, ledger["rules"]["horizon"])
        for row in held
    ]
    coverage = ledger["coverage"]
    uncertain = bool(
        ledger["counts"]["unknown"]
        or coverage["incomplete_runs"]
        or coverage["invalid_sources"]
        or not coverage["runs"]
    )
    if uncertain:
        issues.append("持仓数量或收盘信号覆盖不完整，暂不合计账户盈亏。")
    points = _series(ledger, window, now=now, uncertain=uncertain)
    if any(p["equity"] is None for p in points):
        issues.append("历史收盘估值有缺口，不跨缺口计算回撤。")
    if any(p["price"] is None for p in positions):
        issues.append("有持仓缺少同日可比价格，暂不合计估值。")
    valid = day is not None and not uncertain and all(p["price"] is not None for p in positions)
    out: Row = dict(
        mode="unavailable",
        phase=state,
        as_of=ledger["as_of"],
        basis_day=day,
        refresh_at=_stamp(_refresh(window, now, first=quotes is None and not has_stocks, missing=not valid)),
        expires_at=_stamp(expiry),
        positions=positions,
        series=points,
        issues=issues,
        market_value=None,
        equity=None,
        floating=None,
        pnl=None,
        liquidation_pnl=None,
    )
    if valid:
        floating = sum((p["floating"] for p in positions), ZERO)
        value = sum((p["value"] for p in positions), ZERO)
        equity = ledger["rules"]["capital"] + ledger["account"]["net"] + floating
        cash = ledger["account"]["cash"]
        if equity != cash + value + ledger["account"]["reserved"]:
            raise ValueError("valuation cash mismatch")
        if not expiry and points and points[-1]["day"] == day and points[-1]["equity"] not in (None, equity):
            raise ValueError("closing equity mismatch")
        out.update(
            mode="live" if expiry else "close",
            market_value=value,
            equity=equity,
            floating=floating,
            pnl=floating + ledger["account"]["net"],
            liquidation_pnl=ledger["account"]["net"] + sum((p["liquidation_pnl"] for p in positions), ZERO),
        )
    out["drawdown"], out["maximum"] = _drawdowns(ledger["rules"]["capital"], points, day, out["equity"])
    return out
