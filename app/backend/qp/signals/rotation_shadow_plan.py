"""Rotation shadow plan, selection and same-day risk binding."""

from __future__ import annotations

import datetime as dt
from collections.abc import Sequence
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from qp.market.kline import DailyBar
from qp.market.trading_calendar import list_open_days as trading_calendar_open_days
from qp.market.trading_calendar import next_open_days as trading_calendar_next_open_days
from qp.models.market import TradingDay
from qp.models.signals import (
    RiskState,
    RotationShadowAccount,
    RotationShadowBar,
    RotationShadowDay,
    RotationShadowRun,
)
from qp.signals.eod import CST
from qp.signals.rotation_shadow_data import (
    BENCHMARK,
    CODES,
    FORWARD_START,
    INITIAL,
    LOOKBACK,
    MIN_AMOUNT,
    NAMES,
    RISK_FRESH_CALENDAR_DAYS,
    RISK_RULE_VERSION,
    RULE,
    SCHEDULE_CONTRACT,
    TOP_K,
    VISIBILITY_LIMITATION,
    Frame,
    _digest,
    _frame,
    _lock,
    parameters,
)


def _now_cst() -> dt.datetime:
    """Call the facade clock so tests can patch ``rotation_shadow.now_cst``."""
    from qp.signals import rotation_shadow

    return rotation_shadow.now_cst()


def _load_frames(session: Session, *, until: dt.date, codes: Sequence[str]) -> dict[str, Frame]:
    grouped: dict[str, list[DailyBar]] = {}
    stmt = (
        select(
            RotationShadowBar.code,
            RotationShadowBar.trade_date,
            RotationShadowBar.open,
            RotationShadowBar.high,
            RotationShadowBar.low,
            RotationShadowBar.close,
            RotationShadowBar.volume,
        )
        .where(RotationShadowBar.trade_date <= until, RotationShadowBar.code.in_(codes))
        .order_by(RotationShadowBar.code, RotationShadowBar.trade_date)
        .execution_options(yield_per=1000)
    )
    for code, day, o, h, lo, cl, volume in session.execute(stmt):
        grouped.setdefault(code, []).append(DailyBar(day, float(o), float(h), float(lo), float(cl), float(volume)))
    return {code: _frame(bars) for code, bars in grouped.items()}


def _ranking(frames: dict[str, Frame], day: dt.date, lookback: int = LOOKBACK) -> list[tuple[float, str]]:
    """All eligible codes, before truncation. Both research controls use this exact universe."""
    ranked = []
    for code, frame in frames.items():
        j = frame.idx.get(day)
        if j is None or j < lookback or (frame.amount20[j] or 0) < MIN_AMOUNT:
            continue
        ranked.append((frame.closes[j] / frame.closes[j - lookback] - 1, code))
    ranked.sort(reverse=True)
    return ranked


def _selection(
    frames: dict[str, Frame], day: dt.date, *, lookback: int = LOOKBACK, top: int = TOP_K
) -> tuple[list[dict[str, Any]], int]:
    ranked = _ranking(frames, day, lookback)
    return (
        [
            {"code": code, "name": NAMES.get(code, code), "score": round(score, 8), "weight": 1 / top}
            for score, code in ranked[:top]
        ],
        len(ranked),
    )


def _ew_weights(frames: dict[str, Frame], day: dt.date) -> dict[str, float]:
    codes = [c for c, f in frames.items() if day in f.idx and (f.amount20[f.idx[day]] or 0) >= MIN_AMOUNT]
    return {c: 1 / len(codes) for c in sorted(codes)} if codes else {}


def _open_days(session: Session, start: dt.date, end: dt.date) -> list[dt.date]:
    return trading_calendar_open_days(session, origin="qp", start=start, end=end)


def _next_open(session: Session, day: dt.date) -> dt.date | None:
    upcoming = trading_calendar_next_open_days(session, day, 1, origin="qp")
    return upcoming[0] if upcoming else None


def _fresh(frames: dict[str, Frame], codes: Sequence[str], day: dt.date) -> list[str]:
    return [code for code in codes if code not in frames or day not in frames[code].idx]


def _closed_session_error(day: dt.date, phase: str) -> str | None:
    if phase != "forward":
        return None
    stamp = _now_cst()
    if day > stamp.date():
        return "future_forward_session"
    if day == stamp.date() and (stamp.hour, stamp.minute) < (15, 5):
        return "session_not_closed"
    return None


def _history_check(session: Session, frames: dict[str, Frame], day: dt.date, codes: Sequence[str]) -> list[str]:
    """A shared calendar defines lookback sessions; no silent row-count stretching."""
    anchor_days = trading_calendar_open_days(
        session,
        origin="qp",
        end=day,
        limit=LOOKBACK + 1,
        descending=True,
    )
    if len(anchor_days) < LOOKBACK + 1:
        return ["calendar_warmup_incomplete"]
    start = anchor_days[-1]
    calendar = {
        date: is_open
        for date, is_open in session.execute(
            select(TradingDay.date, TradingDay.is_open).where(
                TradingDay.origin == "qp", TradingDay.date >= start, TradingDay.date <= day
            )
        )
    }
    missing = []
    for code in codes:
        f = frames.get(code)
        if f is None:
            missing.append(code)
            continue
        if any(start <= b.date <= day and calendar.get(b.date) is not True for b in f.bars):
            missing.append(code)
            continue
        # Do not penalize a genuine new listing for dates before its first bar.
        first = f.bars[0].date
        expected = [d for d in anchor_days if d >= first]
        if any(d not in f.idx for d in expected):
            missing.append(code)
    return missing


def _calendar_holes(session: Session, frames: dict[str, Frame], first: dt.date, last: dt.date) -> list[str]:
    states = {
        date: is_open
        for date, is_open in session.execute(
            select(TradingDay.date, TradingDay.is_open).where(
                TradingDay.origin == "qp", TradingDay.date >= first, TradingDay.date <= last
            )
        )
    }
    observed = {b.date for frame in frames.values() for b in frame.bars if first <= b.date <= last}
    cursor = first
    unknown = []
    while cursor <= last:
        # Calendar completeness is explicit, including weekends/holidays. A date
        # absent from every price source is still not silently a closed session.
        if cursor not in states or (cursor in observed and states[cursor] is not True):
            unknown.append(str(cursor))
        cursor += dt.timedelta(days=1)
    return unknown


def _input_digest(frames: dict[str, Frame], day: dt.date) -> str:
    payload = []
    for code, frame in sorted(frames.items()):
        j = frame.idx.get(day)
        if j is None:
            continue
        payload.append(
            [
                code,
                [
                    [b.date.isoformat(), b.open, b.high, b.low, b.close, b.volume]
                    for b in frame.bars[max(0, j - LOOKBACK) : j + 1]
                ],
            ]
        )
    return _digest(payload)


def _binding_record(selection: dict[str, Any]) -> dict[str, Any]:
    observed = selection.get("observed_at")
    created = selection.get("created_at")
    decided = selection.get("decided_at")
    return {
        "status": selection["status"],
        "level": selection.get("level"),
        "observation_id": selection.get("observation_id"),
        "observed_at": None if observed is None else observed.isoformat(),
        "created_at": None if created is None else created.isoformat(),
        "decided_at": None if decided is None else decided.isoformat(),
        "used_previous_ok": False,
        "history_diagnostic": selection.get("history_diagnostic"),
        "snapshot_isolation": selection.get("snapshot_isolation"),
    }


def _plan(
    session: Session, account: RotationShadowAccount, frames: dict[str, Frame], day: dt.date, execute: dt.date | None
) -> RotationShadowRun:
    selected, universe = _selection(frames, day)
    decided_at, snapshot_isolation, rows = _read_risk_snapshot(session)
    # The observation must belong to the plan's signal date, but the plan itself
    # can be frozen later: initialize() freezes the next-open plan the following
    # morning, and a holiday can separate signal date and decision date.
    # bind_same_day_risk() already enforces observed_at.date() == day.
    binding = bind_same_day_risk(rows, day, decided_at)
    binding["snapshot_isolation"] = snapshot_isolation
    detail = {
        "parameters_sha256": _digest(account.parameters),
        "input_sha256": _input_digest(frames, day),
        "ew_weights": _ew_weights(frames, day),
        "risk_rule_version": RISK_RULE_VERSION,
        "risk_observation_id": binding.get("observation_id"),
        "risk_binding": _binding_record(binding),
        "schedule": SCHEDULE_CONTRACT,
        "visibility_limitation": VISIBILITY_LIMITATION,
    }
    if binding["status"] != "unverified":
        detail["decided_at"] = decided_at.isoformat()
    row = RotationShadowRun(
        rule_version=account.rule_version,
        phase=account.phase,
        signal_date=day,
        execute_date=execute,
        status="pending",
        universe=universe,
        top_k=TOP_K,
        selected=selected,
        detail=detail,
    )
    session.add(row)
    session.flush()
    return row


def initialize(
    session: Session,
    *,
    start_date: dt.date = FORWARD_START,
    phase: str = "forward",
    rule_version: str = RULE,
    codes: Sequence[str] = CODES,
) -> dict[str, Any]:
    """Register a fresh-money account and persist its initial, next-open plan."""
    if phase not in ("forward", "replay"):
        raise ValueError("bad_phase")
    if phase == "forward" and start_date < _now_cst().date():
        return {"ok": False, "error": "cannot_backdate_forward_start"}
    if BENCHMARK not in codes or len(set(codes)) != len(codes) or any(c not in CODES for c in codes):
        return {"ok": False, "error": "invalid_registered_universe"}
    _lock(session, rule_version, phase)
    old = session.get(RotationShadowAccount, (rule_version, phase))
    if old is not None:
        return {"ok": True, "skipped": "already_initialized", "start": str(old.start_date)}
    if phase == "forward":
        stamp = _now_cst()
        if stamp.date() >= start_date and (stamp.hour, stamp.minute) >= (9, 30):
            return {"ok": False, "error": "forward_registration_after_open"}
    baseline = session.scalar(
        select(func.max(TradingDay.date)).where(
            TradingDay.origin == "qp", TradingDay.is_open.is_(True), TradingDay.date < start_date
        )
    )
    if baseline is None:
        return {"ok": False, "error": "baseline_calendar_missing"}
    first = _next_open(session, baseline)
    if first != start_date:
        return {"ok": False, "error": "start_is_not_next_open_session"}
    closed_error = _closed_session_error(baseline, phase)
    if closed_error:
        return {"ok": False, "error": closed_error}
    frames = _load_frames(session, until=baseline, codes=codes)
    missing = _fresh(frames, codes, baseline)
    if missing:
        return {"ok": False, "error": "baseline_bars_missing", "missing_codes": missing}
    history_missing = _history_check(session, frames, baseline, codes)
    if history_missing:
        return {"ok": False, "error": "ranking_warmup_session_gap", "missing_codes": history_missing}
    selected, universe = _selection(frames, baseline)
    if universe < TOP_K:
        return {"ok": False, "error": "insufficient_warmup_universe", "eligible": universe}
    params = parameters(codes)
    account = RotationShadowAccount(
        rule_version=rule_version,
        phase=phase,
        start_date=start_date,
        baseline_date=baseline,
        parameters=params,
        quality={"status": "ready", "message": "基线已锁定，等待前向交易日"},
    )
    session.add(account)
    cash_state = {"cash": INITIAL, "shares": {}}
    session.add(
        RotationShadowDay(
            rule_version=rule_version,
            phase=phase,
            trade_date=baseline,
            session_index=-1,
            nav=INITIAL,
            cash=INITIAL,
            invested=0,
            positions={},
            benchmark_nav=INITIAL,
            ew_nav=INITIAL,
            exposure=0,
            detail={
                "baseline": True,
                "state": {"benchmark": dict(cash_state), "ew": dict(cash_state)},
                "marks": {},
                "input_sha256": _input_digest(frames, baseline),
            },
        )
    )
    session.flush()
    plan = _plan(session, account, frames, baseline, first)
    return {
        "ok": True,
        "phase": phase,
        "baseline": str(baseline),
        "start": str(start_date),
        "plan_id": plan.id,
        "eligible": universe,
        "selected": selected,
        "parameters_sha256": _digest(params),
    }


def _aware(value: dt.datetime) -> dt.datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=CST)
    return value.astimezone(CST)


def _read_risk_snapshot(session: Session) -> tuple[dt.datetime, str, list[Any]]:
    """Read risk_state from a snapshot established before decided_at is sampled.

    The caller's transaction stays at the engine default. This opens a separate
    REPEATABLE READ transaction, runs one statement to establish its snapshot,
    then samples _now_cst(). The following read cannot see a commit that lands
    after that snapshot, including one that commits while this read waits.
    """
    engine = session.get_bind().engine
    with engine.connect().execution_options(isolation_level="REPEATABLE READ") as conn:
        with conn.begin():
            conn.execute(text("SELECT 1"))
            decided_at = _now_cst()
            rows = list(
                conn.execute(select(RiskState.id, RiskState.level, RiskState.observed_at, RiskState.created_at))
            )
            isolation = str(conn.execute(text("SHOW transaction_isolation")).scalar_one())
    return decided_at, isolation, rows


def bind_same_day_risk(rows: Sequence[Any], signal_date: dt.date, decided_at: dt.datetime) -> dict[str, Any]:
    """Choose a same-day row from an already-taken snapshot.

    The snapshot, not a later SELECT, is the visibility boundary. Yesterday's ok
    is not a substitute. Same-day ties use observed_at, then created_at, then id.
    That key is not commit order: observed_at is the EOD entry clock, created_at
    is the writer's transaction start, and id is only a stable tie-break.
    """
    decided = _aware(decided_at)
    visible: list[tuple[dt.datetime, Any]] = []
    same_day: list[tuple[dt.datetime, Any]] = []
    for row in rows:
        observed = _aware(row.observed_at)
        created = _aware(row.created_at)
        if observed <= decided and created <= decided:
            visible.append((observed, row))
            if observed.astimezone(CST).date() == signal_date:
                same_day.append((observed, row))
    if same_day:
        observed, row = max(same_day, key=lambda item: (item[0], _aware(item[1].created_at), item[1].id or 0))
        return {
            "status": "fresh",
            "level": str(row.level),
            "observation_id": row.id,
            "observed_at": observed,
            "created_at": _aware(row.created_at),
            "decided_at": decided,
            "used_previous_ok": False,
        }
    if not visible:
        return {
            "status": "missing",
            "history_diagnostic": "absent",
            "level": None,
            "observation_id": None,
            "observed_at": None,
            "created_at": None,
            "decided_at": decided,
            "used_previous_ok": False,
        }
    observed, row = max(visible, key=lambda item: (item[0], _aware(item[1].created_at), item[1].id or 0))
    stale_before = decided - dt.timedelta(days=RISK_FRESH_CALENDAR_DAYS)
    if observed < stale_before:
        return {
            "status": "stale",
            "history_diagnostic": "stale",
            "level": str(row.level),
            "observation_id": row.id,
            "observed_at": observed,
            "created_at": _aware(row.created_at),
            "decided_at": decided,
            "used_previous_ok": False,
        }
    return {
        "status": "assessment_pending",
        "history_diagnostic": "not_qualified",
        "level": None,
        "observation_id": None,
        "observed_at": None,
        "created_at": None,
        "decided_at": decided,
        "used_previous_ok": False,
    }
