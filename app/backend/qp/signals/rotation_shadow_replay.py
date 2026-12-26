"""Rotation shadow replay, step, metrics and summary."""

from __future__ import annotations

import datetime as dt
import math
import statistics
from collections.abc import Sequence
from typing import Any, TypedDict

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from qp.market.kline import DailyBar
from qp.market.trading_calendar import day_status as trading_calendar_day_status
from qp.models.market import TradingDay
from qp.models.signals import (
    RotationShadowAccount,
    RotationShadowDay,
    RotationShadowRun,
)
from qp.signals.rotation_shadow_data import (
    BENCHMARK,
    COMMISSION,
    FORWARD_START,
    GROWTH_CODES,
    LOT,
    MIN_COMMISSION,
    NAMES,
    REBALANCE,
    RISK_RULE_VERSION,
    RULE,
    SCHEDULE_CONTRACT,
    SLIPPAGE,
    VISIBILITY_LIMITATION,
    DataIssue,
    _digest,
    _lock,
    parameters,
    sync_bars,
)
from qp.signals.rotation_shadow_plan import (
    _aware,
    _calendar_holes,
    _closed_session_error,
    _fresh,
    _history_check,
    _load_frames,
    _next_open,
    _open_days,
    _plan,
)


class _ControlPortfolio(TypedDict):
    cash: float
    shares: dict[str, int]


def _now_cst() -> dt.datetime:
    """Call the facade clock so tests can patch ``rotation_shadow.now_cst``."""
    from qp.signals import rotation_shadow

    return rotation_shadow.now_cst()


def _unverified_selection() -> dict[str, Any]:
    return {
        "status": "unverified",
        "level": None,
        "observation_id": None,
        "observed_at": None,
        "created_at": None,
        "decided_at": None,
        "used_previous_ok": False,
    }


def _selection_from_plan(plan: RotationShadowRun) -> dict[str, Any]:
    """Use the binding frozen with the plan. Do not invent a clock or re-query."""
    detail = plan.detail or {}
    binding = detail.get("risk_binding")
    if not detail.get("decided_at") or not isinstance(binding, dict):
        return _unverified_selection()
    observed = binding.get("observed_at")
    created = binding.get("created_at")
    return {
        "status": binding.get("status") or "unverified",
        "level": binding.get("level"),
        "observation_id": binding.get("observation_id"),
        "observed_at": _aware(dt.datetime.fromisoformat(observed)) if observed else None,
        "created_at": _aware(dt.datetime.fromisoformat(created)) if created else None,
        "decided_at": _aware(dt.datetime.fromisoformat(detail["decided_at"])),
        "used_previous_ok": False,
        "history_diagnostic": binding.get("history_diagnostic"),
        "snapshot_isolation": binding.get("snapshot_isolation"),
    }


def _increase_blocked(selection: dict[str, Any], codes: set[str]) -> set[str]:
    """Codes that must not be opened or increased. Reductions stay allowed."""
    if selection["status"] in {"missing", "stale", "assessment_pending", "unverified"}:
        return set(codes)
    level = selection.get("level")
    if level == "ok":
        return set()
    if level == "growth_blocked":
        return {code for code in codes if code in GROWTH_CODES}
    return set(codes)


def _risk_gate_record(selection: dict[str, Any], blocked: set[str]) -> dict[str, Any]:
    status = selection["status"]
    level = selection.get("level")
    if status in {"missing", "stale", "assessment_pending", "unverified"}:
        exposure = "blocked"
    elif level == "growth_blocked":
        exposure = "growth_capped"
    elif level == "ok":
        exposure = "open"
    else:
        exposure = "blocked"
    observed = selection.get("observed_at")
    created = selection.get("created_at")
    decided = selection.get("decided_at")
    return {
        "rule_version": RISK_RULE_VERSION,
        "level": level,
        "reason": status,
        "new_exposure": exposure,
        "increase_blocked": sorted(blocked),
        "forced_liquidation": False,
        "benchmarks_ungated": True,
        "benchmark_policy": "ungated_control",
        "ew_policy": "ungated_control",
        "decided_at": None if decided is None else decided.isoformat(),
        "observation_id": selection.get("observation_id"),
        "observation_observed_at": None if observed is None else observed.isoformat(),
        "observation_created_at": None if created is None else created.isoformat(),
        "schedule": SCHEDULE_CONTRACT,
        "same_day_assessment_required": True,
        "previous_ok_is_substitute": False,
        "history_diagnostic": selection.get("history_diagnostic"),
        "snapshot_isolation": selection.get("snapshot_isolation"),
        "visibility": "repeatable-read snapshot taken before decided_at; same-day filter applies only inside it",
        "visibility_limitation": VISIBILITY_LIMITATION,
        "effective_boundary": "new plans and day rows only; existing nav and historical plans are not rewritten",
        "nav_rewritten": False,
    }


def _cap_increases(desired: dict[str, int], shares: dict[str, int], blocked: set[str]) -> dict[str, int]:
    capped = dict(desired)
    for code in blocked:
        capped[code] = min(capped.get(code, 0), shares.get(code, 0))
        if capped[code] <= 0:
            capped.pop(code, None)
    return capped


def _trade(
    cash: float,
    shares: dict[str, int],
    target: dict[str, float],
    bars: dict[str, DailyBar],
    *,
    increase_blocked: set[str] | None = None,
    cost_multiple: int = 1,
) -> tuple[float, list[dict[str, Any]], float, float]:
    """Real raw-price lots; sell every reduction before any buy, both sides costed."""
    if cost_multiple not in (1, 2):
        raise ValueError("expected standard or double costs")
    commission, slippage, minimum = COMMISSION * cost_multiple, SLIPPAGE * cost_multiple, MIN_COMMISSION * cost_multiple
    needed = set(shares) | set(target)
    if needed - bars.keys():
        raise DataIssue("execution_bar_missing")
    if any(bars[c].volume <= 0 for c in needed):
        raise DataIssue("execution_volume_zero")
    value_open = cash + sum(qty * bars[code].open for code, qty in shares.items())
    budget = value_open * (1 - 2 * (commission + slippage))
    desired = {
        code: math.floor(budget * weight / (bars[code].open * (1 + slippage)) / LOT) * LOT
        for code, weight in target.items()
        if weight > 0
    }
    if increase_blocked:
        desired = _cap_increases(desired, shares, increase_blocked)
    traded = 0.0
    fills = []
    for side in ("sell", "buy"):
        for code in sorted(needed):
            difference = desired.get(code, 0) - shares.get(code, 0)
            if (side == "sell" and difference >= 0) or (side == "buy" and difference <= 0):
                continue
            qty = abs(difference)
            price = bars[code].open * (1 - slippage if side == "sell" else 1 + slippage)
            if side == "buy":
                affordable = math.floor(max(0, cash - minimum) / (price * (1 + commission)) / LOT) * LOT
                qty = min(qty, affordable)
            if qty <= 0:
                continue
            amount = qty * price
            fee = max(amount * commission, minimum)
            cash = round(cash + (amount - fee if side == "sell" else -amount - fee), 4)
            shares[code] = shares.get(code, 0) + (qty if side == "buy" else -qty)
            if not shares[code]:
                del shares[code]
            traded += amount
            fills.append({"code": code, "side": side, "qty": qty, "price": round(price, 8), "fee": round(fee, 4)})
    if cash < -0.0001 or any(q < 0 or q % LOT for q in shares.values()):
        raise DataIssue("account_invariant_failed")
    return cash, fills, traded, value_open


def _mark(cash: float, shares: dict[str, int], bars: dict[str, DailyBar]) -> float:
    if set(shares) - bars.keys():
        raise DataIssue("mark_bar_missing")
    return round(cash + sum(qty * bars[code].close for code, qty in shares.items()), 4)


def _quality(account: RotationShadowAccount, day: dt.date, error: str, **details: Any) -> dict[str, Any]:
    account.quality = {"status": "blocked", "message": error, "stale_date": str(day), **details}
    return {"ok": False, "error": error, "date": str(day), **details}


def replay(
    session: Session, *, until: dt.date | None = None, phase: str = "forward", rule_version: str = RULE
) -> dict[str, Any]:
    """Advance a registered account; batch and incremental calls are identical."""
    until = until or _now_cst().date()
    closed_error = _closed_session_error(until, phase)
    if closed_error:
        return {"ok": False, "error": closed_error}
    _lock(session, rule_version, phase)
    account = session.get(RotationShadowAccount, (rule_version, phase))
    if account is None:
        return {"ok": False, "error": "not_initialized", "phase": phase}
    codes = tuple(account.parameters["universe_codes"])
    if account.parameters != parameters(codes):
        return _quality(account, until, "registered_parameters_changed")
    last = session.scalar(
        select(RotationShadowDay)
        .where(RotationShadowDay.rule_version == rule_version, RotationShadowDay.phase == phase)
        .order_by(RotationShadowDay.trade_date.desc())
        .limit(1)
    )
    if last is None:
        return _quality(account, until, "baseline_state_missing")
    days = _open_days(session, last.trade_date + dt.timedelta(days=1), until)
    calendar_status = trading_calendar_day_status(session, until, origin="qp")
    if calendar_status.state == "unknown" and until > last.trade_date:
        return _quality(
            account,
            until,
            "calendar_day_unknown",
            calendar_reason=calendar_status.reason,
        )
    if not days:
        return {"ok": True, "skipped": "up_to_date", "last": str(last.trade_date), "days": 0}
    frames = _load_frames(session, until=until, codes=codes)
    calendar_gaps = _calendar_holes(session, frames, last.trade_date + dt.timedelta(days=1), until)
    if calendar_gaps:
        return _quality(account, until, "交易日历缺口，暂停时钟推进", missing_dates=calendar_gaps)
    cash = float(last.cash)
    shares = {c: int(q) for c, q in last.positions.items()}
    state = last.detail["state"]
    benchmark: _ControlPortfolio = {
        "cash": float(state["benchmark"]["cash"]),
        "shares": dict(state["benchmark"]["shares"]),
    }
    ew: _ControlPortfolio = {"cash": float(state["ew"]["cash"]), "shares": dict(state["ew"]["shares"])}
    plans = {
        row.signal_date: row
        for row in session.scalars(
            select(RotationShadowRun)
            .where(
                RotationShadowRun.rule_version == rule_version,
                RotationShadowRun.phase == phase,
                RotationShadowRun.status == "pending",
            )
            .order_by(RotationShadowRun.signal_date)
        )
    }
    count = executed = 0
    index = int(last.session_index)
    for day in days:
        missing = _fresh(frames, codes, day)
        if missing:
            return {**_quality(account, day, "当日行情未齐，净值与调仓均未推进", missing_codes=missing), "days": count}
        bars = {code: f.bars[f.idx[day]] for code, f in frames.items()}
        jumps = []
        for code, f in frames.items():
            j = f.idx[day]
            if j:
                gap = bars[code].close / f.bars[j - 1].close - 1
                if gap < -0.25 or gap > 0.40:
                    jumps.append(code)
        if jumps:
            return {
                **_quality(account, day, "价格大幅跳变，需核验份额折算/数据后恢复", missing_codes=jumps),
                "days": count,
            }
        if (index + 2) % REBALANCE == 0:
            missing_history = _history_check(session, frames, day, codes)
            if missing_history:
                return _quality(account, day, "ranking_warmup_session_gap", missing_codes=missing_history)
        if index < 0 or (index + 1) % REBALANCE == 0:
            if not plans:
                return _quality(account, day, "persisted_rebalance_plan_missing")
        due = [p for p in plans.values() if p.signal_date < day and (p.execute_date is None or p.execute_date == day)]
        if len(due) > 1 or any(p.execute_date is not None and p.execute_date < day for p in plans.values()):
            return _quality(account, day, "pending_plan_clock_conflict")
        plan = due[0] if due else None
        selection: dict[str, Any] | None = None
        increase_blocked: set[str] = set()
        if plan is not None:
            # Only infer next date for a plan persisted before the calendar horizon.
            if _next_open(session, plan.signal_date) != day:
                return _quality(account, day, "execution_is_not_next_open")
            if plan.detail.get("parameters_sha256") != _digest(account.parameters):
                return _quality(account, day, "plan_parameters_changed")
            target = {s["code"]: float(s["weight"]) for s in plan.selected}
            selection = _selection_from_plan(plan)
            increase_blocked = _increase_blocked(selection, set(shares) | set(target))
            if selection["status"] != "unverified":
                plan.detail = {**plan.detail, "risk_gate": _risk_gate_record(selection, increase_blocked)}
            # Daily OHLC lock is an explicitly conservative fill approximation.
            for code in (
                set(shares)
                | set(target)
                | set(ew["shares"])
                | set(plan.detail["ew_weights"])
                | set(benchmark["shares"])
                | {BENCHMARK}
            ):
                f = frames[code]
                j = f.idx[day]
                if bars[code].volume <= 0:
                    return _quality(account, day, "零成交量无法确认成交，纸面账本暂停", missing_codes=[code])
                if j and bars[code].high - bars[code].low <= 0.0001:
                    change = bars[code].open / f.bars[j - 1].close - 1
                    if abs(change) >= 0.095:
                        return _quality(account, day, "涨跌停无法确认成交，纸面账本暂停", missing_codes=[code])
            cash, fills, traded, value_open = _trade(cash, shares, target, bars, increase_blocked=increase_blocked)
            plan.status = "executed"
            plan.execute_date = day
            plan.fills = fills
            plan.nav_before = round(value_open, 4)
            plan.turnover = round(traded / value_open, 4) if value_open > 0 else 0
            ew["cash"], ew_fills, _, _ = _trade(ew["cash"], ew["shares"], dict(plan.detail["ew_weights"]), bars)
            bench_fills: list[dict[str, Any]] = []
            if index < 0:  # buy-and-hold, not silently rebalanced every 20 days
                benchmark["cash"], bench_fills, _, _ = _trade(
                    benchmark["cash"], benchmark["shares"], {BENCHMARK: 1.0}, bars
                )
            plan.detail = {**plan.detail, "ew_fills": ew_fills, "benchmark_fills": bench_fills}
            plans.pop(plan.signal_date)
            executed += 1
        nav = _mark(cash, shares, bars)
        bench_nav = _mark(benchmark["cash"], benchmark["shares"], bars)
        ew_nav = _mark(ew["cash"], ew["shares"], bars)
        index += 1
        invested = round(nav - cash, 4)
        row = RotationShadowDay(
            rule_version=rule_version,
            phase=phase,
            trade_date=day,
            session_index=index,
            nav=nav,
            cash=cash,
            invested=invested,
            positions=dict(shares),
            benchmark_nav=bench_nav,
            ew_nav=ew_nav,
            exposure=invested / nav if nav else 0,
            detail={
                "baseline": False,
                "bars": len(bars),
                "state": {
                    "benchmark": {"cash": benchmark["cash"], "shares": dict(benchmark["shares"])},
                    "ew": {"cash": ew["cash"], "shares": dict(ew["shares"])},
                },
                "marks": {c: {"close": bars[c].close, "value": round(q * bars[c].close, 4)} for c, q in shares.items()},
                "input_sha256": _digest(
                    [[c, str(day), b.open, b.high, b.low, b.close, b.volume] for c, b in sorted(bars.items())]
                ),
                "risk_gate": _risk_gate_record(selection, increase_blocked)
                if selection is not None
                else {
                    "rule_version": RISK_RULE_VERSION,
                    "reason": "no_rebalance",
                    "level": None,
                    "new_exposure": "no_order",
                    "forced_liquidation": False,
                    "benchmarks_ungated": True,
                    "benchmark_policy": "ungated_control",
                    "ew_policy": "ungated_control",
                    "nav_rewritten": False,
                    "effective_boundary": (
                        "new day rows written by this process only; existing nav rows are not rewritten"
                    ),
                },
            },
        )
        session.add(row)
        if plan is not None:
            plan.nav_after = nav
        # Crucial: persist the last known close's plan without requiring future bars.
        if (index + 1) % REBALANCE == 0:
            new_plan = _plan(session, account, frames, day, _next_open(session, day))
            plans[day] = new_plan
        count += 1
    session.flush()
    account.quality = {"status": "ok", "message": "纸面持仓与两条成本一致基准已更新", "last_checked": str(until)}
    return {"ok": True, "days": count, "runs_executed": executed, "last": str(days[-1]), "phase": phase}


def step(
    session: Session, *, as_of: dt.date | None = None, fetcher: Any | None = None, rule_version: str = RULE
) -> dict[str, Any]:
    as_of = as_of or _now_cst().date()
    closed_error = _closed_session_error(as_of, "forward")
    if closed_error:
        return {"ok": False, "error": closed_error}
    _lock(session, rule_version, "forward")
    account = session.get(RotationShadowAccount, (rule_version, "forward"))
    if account is None:
        return {"ok": False, "error": "initialize_forward_account_first"}
    out = sync_bars(session, as_of=as_of, codes=account.parameters["universe_codes"], fetcher=fetcher)
    revisions = [c for c, reason in out["failed"].items() if "revision" in reason]
    if revisions:
        return {**_quality(account, as_of, "行情源历史价格修订，暂停推进", missing_codes=revisions), "sync": out}
    result = replay(session, until=as_of, rule_version=rule_version)
    result["sync"] = out
    if as_of >= account.start_date:
        last = session.scalar(
            select(func.max(RotationShadowDay.trade_date)).where(
                RotationShadowDay.rule_version == rule_version, RotationShadowDay.phase == "forward"
            )
        )
        calendar_status = trading_calendar_day_status(session, as_of, origin="qp")
        if calendar_status.state == "unknown" or (calendar_status.state == "open" and (last is None or last < as_of)):
            return {**_quality(account, as_of, "行情或交易日历未齐，尚未生成今日净值"), "sync": out}
    return result


def _metrics(navs: Sequence[float], dates: Sequence[dt.date]) -> dict[str, Any]:
    if not navs:
        return {k: None for k in ("total_return", "cagr", "vol", "sharpe", "max_drawdown")}
    total = navs[-1] / navs[0] - 1
    peak = navs[0]
    mdd = 0.0
    for value in navs:
        peak = max(peak, value)
        mdd = max(mdd, 1 - value / peak)
    rets = [b / a - 1 for a, b in zip(navs, navs[1:], strict=False)]
    vol = statistics.pstdev(rets) * math.sqrt(252) if len(rets) > 1 else None
    elapsed = (dates[-1] - dates[0]).days
    cagr = (navs[-1] / navs[0]) ** (365.25 / elapsed) - 1 if elapsed >= 365 else None
    sharpe = statistics.mean(rets) * 252 / vol if vol and len(rets) >= 20 else None
    return {
        "total_return": round(total, 8),
        "cagr": round(cagr, 8) if cagr is not None else None,
        "vol": round(vol, 8) if vol is not None else None,
        "sharpe": round(sharpe, 4) if sharpe is not None else None,
        "max_drawdown": round(mdd, 8),
    }


def _run_dict(run: RotationShadowRun) -> dict[str, Any]:
    return {
        "id": run.id,
        "signal_date": str(run.signal_date),
        "execute_date": str(run.execute_date) if run.execute_date else None,
        "status": run.status,
        "universe": run.universe,
        "nav_before": float(run.nav_before) if run.nav_before is not None else None,
        "nav_after": float(run.nav_after) if run.nav_after is not None else None,
        "turnover": float(run.turnover) if run.turnover is not None else None,
        "selected": run.selected,
        "fills": run.fills,
        "detail": run.detail,
    }


def _performance_versions(days: Sequence[RotationShadowDay]) -> dict[str, Any]:
    ruled = sum(1 for row in days if (row.detail or {}).get("risk_gate", {}).get("rule_version") == RISK_RULE_VERSION)
    return {
        "current_rule": RISK_RULE_VERSION,
        "ruled_days": ruled,
        "unmarked_days": len(days) - ruled,
        "nav_rewritten": False,
    }


def summary(
    session: Session, rule_version: str = RULE, *, phase: str = "forward", series: bool = True, runs_limit: int = 30
) -> dict[str, Any]:
    account = session.get(RotationShadowAccount, (rule_version, phase))
    empty = {
        "rule_version": rule_version,
        "phase": phase,
        "forward_start": str(FORWARD_START),
        "parameters": parameters(),
        "days": 0,
        "start": None,
        "last_date": None,
        "nav": None,
        "cash": None,
        "total_return": None,
        "metrics": None,
        "benchmark": {"nav": None, "metrics": None},
        "ew": {"nav": None, "metrics": None},
        "positions": [],
        "runs": [],
        "last_run": None,
        "pending": None,
        "next_rebalance_date": None,
        "next_execute_date": None,
        "series": [],
        "quality": None,
    }
    if account is None:
        return empty
    days = list(
        session.scalars(
            select(RotationShadowDay)
            .where(RotationShadowDay.rule_version == rule_version, RotationShadowDay.phase == phase)
            .order_by(RotationShadowDay.trade_date)
        )
    )
    if not days:
        return {**empty, "quality": account.quality}
    dates = [row.trade_date for row in days]
    navs = [float(row.nav) for row in days]
    bench, ew = [], []
    for row in days:
        if row.benchmark_nav is None or row.ew_nav is None:
            raise DataIssue(f"missing_control_nav:{row.trade_date}")
        bench.append(float(row.benchmark_nav))
        ew.append(float(row.ew_nav))
    latest = days[-1]
    marks = latest.detail.get("marks", {})
    positions = [
        {
            "code": c,
            "name": NAMES.get(c, c),
            "shares": int(q),
            "close": marks.get(c, {}).get("close"),
            "value": marks.get(c, {}).get("value"),
            "weight": marks.get(c, {}).get("value", 0) / float(latest.nav),
        }
        for c, q in latest.positions.items()
    ]
    positions.sort(key=lambda item: -(item["weight"] or 0))
    runs = list(
        session.scalars(
            select(RotationShadowRun)
            .where(RotationShadowRun.rule_version == rule_version, RotationShadowRun.phase == phase)
            .order_by(RotationShadowRun.signal_date.desc())
            .limit(runs_limit)
        )
    )
    pending = next((r for r in runs if r.status == "pending"), None)
    next_signal = None
    next_execute = pending.execute_date if pending else None
    if pending:
        next_signal = pending.signal_date
    elif runs:
        future = list(
            session.scalars(
                select(TradingDay.date)
                .where(TradingDay.origin == "qp", TradingDay.is_open.is_(True), TradingDay.date > runs[0].signal_date)
                .order_by(TradingDay.date)
                .limit(REBALANCE)
            )
        )
        if len(future) == REBALANCE:
            next_signal = future[-1]
            next_execute = _next_open(session, next_signal)
    metric = _metrics(navs, dates)
    result = {
        **empty,
        "parameters": account.parameters,
        "forward_start": str(account.start_date) if phase == "forward" else str(FORWARD_START),
        "days": sum(not row.detail.get("baseline", False) for row in days),
        "start": str(dates[0]),
        "last_date": str(dates[-1]),
        "nav": navs[-1],
        "cash": float(latest.cash),
        "total_return": metric["total_return"],
        "metrics": metric,
        "benchmark": {"nav": bench[-1], "metrics": _metrics(bench, dates)},
        "ew": {"nav": ew[-1], "metrics": _metrics(ew, dates)},
        "positions": positions,
        "runs": [_run_dict(r) for r in runs],
        "last_run": _run_dict(runs[0]) if runs else None,
        "pending": _run_dict(pending) if pending else None,
        "next_rebalance_date": str(next_signal) if next_signal else None,
        "next_execute_date": str(next_execute) if next_execute else None,
        "quality": account.quality,
        "risk_gate": latest.detail.get("risk_gate"),
        "risk_rule_version": RISK_RULE_VERSION,
        "performance_versions": _performance_versions(days),
        "benchmark_policy": "ungated_control",
        "ew_policy": "ungated_control",
    }
    if series:
        result["series"] = [
            {"date": str(d), "nav": n, "benchmark_nav": b, "ew_nav": e}
            for d, n, b, e in zip(dates, navs, bench, ew, strict=False)
        ]
    return result
