"""Join dated rank snapshots to the native ETF clock, without persisting any trades.

Only an original after-close journal page may nominate stocks. At each page's
cutoff use the append-only industry ETF bars and the matching scheduled risk
snapshot. Never consult today's rankings to fill a historical order.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from qp.market import trading_calendar as calendar
from qp.models.signals import EodRun, RiskSnapshot
from qp.models.signals import RotationShadowBar as Bar
from qp.research.trend.signals import BENCH
from qp.signals.chain_base import CST
from qp.signals.data_quality import HORIZON, missing_macro
from qp.signals.risk import gate_action
from qp.signals.sector_strength import NAMES, compare
from qp.signals.stock_journal import checked_panel, read_journal

Row = dict[str, Any]
Day = dt.date
Marks = dict[tuple[Day, str], Row]
Pages = dict[Day, Row]


def _at(day: Day, hour: int, minute: int = 0) -> dt.datetime:
    return dt.datetime.combine(day, dt.time(hour, minute), tzinfo=CST)


def _feed(day: Day | None, state: str, message: str) -> Row:
    return dict(day=day, state=state, message=message)


def _waiting(day: Day | None, now: dt.datetime) -> Row:
    if day is not None and now.date() == day:
        return _feed(day, "waiting", "等待同日个股日线和排名，通常晚间更新。")
    return _feed(day, "unavailable", "本批次没有可核对的个股收盘档案，不用旧排名补单。")


def _leaders(
    day: Day,
    page: Row,
    run: EodRun,
    risk: RiskSnapshot | None,
    history: list[Day],
    bars: dict[tuple[Day, str], tuple[float, dt.datetime]],
) -> tuple[list[Row], Row]:
    at = dt.datetime.fromisoformat(page["at"])
    if (
        not run.finished_at
        or not _at(day, 15) <= run.finished_at <= at
        or risk is None
        or not _at(day, 15) <= risk.decision_at <= run.finished_at
    ):
        return [], _feed(day, "unavailable", "收盘批次或风控时间无法核对。")
    if missing_macro(risk, at) or risk.level not in ("ok", "growth_blocked"):
        return [], _feed(day, "blocked", "风控限制或宏观数据不全，暂停新增个股。")
    if not page["panel"]:
        return [], _feed(day, "unavailable", "个股排名不可用，已有持仓仍按日线核算。")
    if len(history) != 65 or str(history[-6]) != page["weight_ceiling"] or str(history[-2]) != page["previous_day"]:
        return [], _feed(day, "unavailable", "行业或个股交易日期不完整。")
    prices: dict[str, list[float]] = {}
    for code in (BENCH, *NAMES):
        prices[code] = [b[0] for d in history if (b := bars.get((d, code))) and b[1] <= at]
    panel = compare(prices)
    if not panel:
        return [], _feed(day, "unavailable", "当批行业价格不完整，暂停新增个股。")
    groups = checked_panel(page["panel"], day, history[-6])["groups"]
    rows = []
    blocked = 0
    missing = 0
    for rank, sector in enumerate(panel["sectors"], 1):
        if not sector["strong"]:
            continue
        etf = sector["code"]
        picks = groups[etf]["picks"]
        if not picks:
            missing += 1
            continue
        pick = picks[0]
        code = pick["code"]
        if gate_action(risk.level, sector["name"], pick["name"]) != "allowed":
            blocked += 1
            continue
        if not page["bars"].get(code, {}).get("close"):
            missing += 1
            continue
        rows.append(
            dict(
                asset="stock",
                code=code,
                name=pick["name"],
                sector=etf,
                rank=rank,
                kind="leader",
                source=day,
                trade_date=day,
                run_id=run.run_id,
                decision_id=-(day.toordinal() * 1_000_000 + int(code)),
                decision_uid=f"stock:{day:%Y%m%d}:{code}",
                attempt_id=f"stock:{page['revision']}:{code}",
                outcome_uid=None,
                revision=None,
                reference_basis="stock_raw",
                horizon=HORIZON,
            )
        )
    message = f"强势行业首名入选 {len(rows)} 只，风控拦截 {blocked} 只。"
    if missing:
        message += f"另有 {missing} 个强势行业缺少合格首名或有效价格。"
    return rows, _feed(day, "ready" if rows or not (blocked or missing) else "blocked", message)


def _execution(row: Row, sessions: list[Day], pages: Pages, now: dt.datetime) -> None:
    """Open on the first following session only. Unknown entries reserve cash."""
    code = row["code"]
    entry = sessions[0]
    due = sessions[HORIZON - 1] if len(sessions) >= HORIZON else None
    row.update(entry_date=entry, expected_exit=due, exit_date=None, entry_open=None, exit_close=None)

    def state(key: str, reason: str, message: str | None = None) -> None:
        row.update(state=key, reason=reason)
        if message:
            row["reason_text"] = message

    if now < _at(entry, 9, 30):
        return state("pending", "awaiting_open")
    bar = pages.get(entry, {}).get("bars", {}).get(code)
    if not bar or bar["status"] in ("invalid", "missing"):
        return state("unknown", "entry_missing", "缺少首个开盘的有效个股日线，暂留资金待核对")
    signal = pages[row["trade_date"]]["bars"][code]
    if pages[entry]["previous_day"] != str(row["trade_date"]) or signal["close"] != bar["previous"]:
        return state("unknown", "price_basis_conflict")
    if bar["status"] == "action":
        return state("unfilled", "stock_action", "买入日涉及除权除息，未模拟买入")
    # Apply the account's existing 9.5% non-executable boundary conservatively.
    if bar["open"] * 1000 >= bar["previous"] * 1095:
        return state("unfilled", "limit_up_no_executable_liquidity")
    row["entry_open"] = Decimal(bar["open"]) / 1000
    if due is None:
        return state("holding", "exit_missing", "交易日历未覆盖到期日，保留持仓待核对")
    if now < _at(due, 15):
        return state("holding", "awaiting_exit")
    if due not in pages:
        return state("holding", "exit_missing")
    end = pages[due]["bars"].get(code)
    if not end or end["status"] != "ok":
        return state("holding", "exit_missing")
    if end["close"] * 1000 <= end["previous"] * 905:
        return state("holding", "limit_down_no_executable_liquidity")
    row.update(exit_date=due, exit_close=Decimal(end["close"]) / 1000)
    state("settled", "stock_exit")


def stock_marks(ledger: Row, days: list[Day], pages: Pages, runs: dict[Day, int]) -> Marks:
    """Use only raw prices on a continuous basis, never a stale pre-action mark."""
    marks: Marks = {}
    for row in ledger["rows"]:
        if row.get("asset") != "stock" or not row["buy"]:
            continue
        code = row["code"]
        previous = row["trade_date"]
        for day in days:
            if day < row["entry_date"] or (row["exit_date"] and day > row["exit_date"]):
                continue
            if pages.get(day, {}).get("previous_day") != str(previous) or not _continuous(pages, day, code):
                break
            previous = day
            bar = pages[day]["bars"][code]
            marks[day, code] = dict(
                price=Decimal(bar["close"]) / 1000, basis="stock_raw", run_id=runs.get(day), outcome_uid=None
            )
    return marks


def _continuous(pages: Pages, day: Day, code: str) -> bool:
    page = pages.get(day)
    if not page:
        return False
    bar = page["bars"].get(code)
    last = pages.get(Day.fromisoformat(page["previous_day"]), {}).get("bars", {}).get(code)
    return bool(bar and last and bar["status"] == "ok" and bar["previous"] == last["close"])


def _protect_basis(row: Row, sessions: list[Day], pages: Pages) -> None:
    if row["state"] not in ("holding", "settled"):
        return
    last = next(reversed(pages))
    for i, day in enumerate(sessions[:HORIZON]):
        if day > last:
            break
        if pages.get(day, {}).get("previous_day") != str(
            sessions[i - 1] if i else row["trade_date"]
        ) or not _continuous(pages, day, row["code"]):
            row.update(
                state="holding",
                reason="price_basis_conflict",
                reason_text="日线缺失、前收冲突或除权除息，保留持仓待核对",
                exit_date=None,
                exit_close=None,
            )
            break


def stock_inputs(db: Session, now: dt.datetime, valid: set[int], source: Row) -> tuple[Row, Pages, dict[Day, int]]:
    """Attach original nominations before the single cash allocation pass."""
    now = now.astimezone(CST)
    latest = source["coverage"]["last_day"]
    feed = _waiting(latest, now)
    pages = {Day.fromisoformat(p["day"]): p for p in read_journal(now)}
    if not pages:
        return feed, {}, {}
    first, last = min(pages), max(pages)
    history = calendar.list_open_days(db, end=first, limit=65, descending=True)[::-1]
    future = calendar.next_open_days(db, last, HORIZON)
    end = future[-1] if future else last
    start = history[0] if history else first
    clock = calendar.list_open_days(db, start=start, end=end)
    gaps = calendar.weekday_gaps(db, start=start, as_of=end)
    if not pages.keys() <= set(clock):
        raise ValueError("stock journal does not match exchange calendar")
    runs = {
        r.decision_date: (r, s)
        for r, s in db.execute(
            select(EodRun, RiskSnapshot)
            .outerjoin(RiskSnapshot, RiskSnapshot.run_id == EodRun.run_id)
            .where(EodRun.run_id.in_(valid), EodRun.decision_date >= first)
        )
    }
    bars = {
        (d, c): (float(v), at)
        for d, c, v, at in db.execute(
            select(Bar.trade_date, Bar.code, Bar.close, Bar.updated_at).where(
                Bar.trade_date.between(start, last),
                Bar.code.in_([BENCH, *NAMES]),
                Bar.volume > 0,
                Bar.updated_at <= now,
            )
        )
    }
    incomplete = 0
    rows: list[Row]
    for day, page in pages.items():
        i = clock.index(day)
        lookback = clock[max(0, i - 64) : i + 1]
        sessions = clock[i + 1 : i + 1 + HORIZON]
        if day not in runs or any(lookback[0] < g <= day for g in gaps):
            rows, status = [], _feed(day, "unavailable", "收盘信号或交易日历待核对。")
        else:
            rows, status = _leaders(day, page, *runs[day], lookback, bars)
        if not sessions or any(day < g <= sessions[0] for g in gaps):
            rows, status = [], _feed(day, "unavailable", "下一个交易日未确认，暂停新增。")
        if day == latest:
            feed = status
        # A missing historical run, calendar or sector panel may hide a
        # funded order. Never present a complete P&L or a new budget then.
        if (
            day != latest
            and page["panel"]
            and status["state"] == "unavailable"
            and any(g["picks"] for g in page["panel"]["groups"])
        ):
            incomplete += 1
        if sessions and any(day < g <= sessions[-1] for g in gaps):
            sessions = [d for d in sessions if not any(day < g <= d for g in gaps)]
        for row in rows:
            _execution(row, sessions, pages, now)
            _protect_basis(row, sessions, pages)
        source["rows"].extend(rows)
    if incomplete:
        source["coverage"]["invalid_sources"] += incomplete
        feed["message"] += f" 有 {incomplete} 个历史个股批次无法核对，暂停展示合计盈亏和新增预算。"
    return feed, pages, {d: r.run_id for d, (r, _) in runs.items()}
