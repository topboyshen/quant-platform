"""Calendar and historical ETF marks for the read-only signal account.

The ledger's own scheduled M4 decisions carry dated closing references, even on
days with no signal. Never substitute a research series, future exit quote or
a previous price for missing evidence. Intraday quotes are a separate source.
"""

from __future__ import annotations

import datetime as dt
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from qp.market import trading_calendar as calendar
from qp.models.chain import ChainAttempt, ChainDecision, ChainOutcome
from qp.models.signals import DecisionOutcome, EodRun, TargetDecision
from qp.signals.chain_base import CST, session_window_ref
from qp.signals.ledger_source import _reminders
from qp.signals.outcome_core import _close_comparison_quantum
from qp.signals.return_convention import RETURN_CONVENTION_VERSION

Row = dict[str, Any]
Marks = dict[tuple[dt.date, str], Row]
_DAY = dt.timedelta(days=1)
_CLOSE = dt.time(15)


def _window(session: Session, start: dt.date, end: dt.date, now: dt.datetime) -> Row:
    today = now.date()
    status = calendar.day_status(session, today)
    previous = calendar.previous_open_day(session, today)
    after = calendar.next_open_days(session, end, 1)
    days = calendar.list_open_days(session, start=start, end=after[0] if after else end)
    # Do not skip unknown weekdays when naming adjacent sessions. The full
    # explicit open-day list and gaps also let callers check individual exits.
    gaps = calendar.weekday_gaps(session, start=min(start - _DAY, previous or start), as_of=after[0] if after else end)
    if previous and any(previous < d < today for d in gaps):
        previous = None
    following = next((day for day in days if day > today), None)
    if following and any(today < d < following for d in gaps):
        following = None
    closed_today = status.is_open and now.time() >= _CLOSE
    return {
        "today_state": status.state,
        "latest_close": (today if closed_today else previous) if status.is_known else None,
        "previous_session": previous,
        "next_session": following,
        "sessions": [d for d in days if d < today or (d == today and closed_today)],
        "open_days": days,
        "gaps": [d for d in gaps if start <= d <= end],
    }


def _closes(session: Session, runs: set[int], codes: set[str], sessions: list[dt.date], now: dt.datetime) -> Marks:
    if not runs or not codes or not sessions:
        return {}
    # Project only the relevant ETF columns. The full frozen-pool and attempt
    # checks have already been applied by _reminders in the same snapshot.
    stmt = (
        select(
            TargetDecision.decision_date,
            TargetDecision.code,
            TargetDecision.id,
            TargetDecision.run_id,
            TargetDecision.reference_close,
            TargetDecision.reference_price_basis,
            EodRun.finished_at,
            func.greatest(EodRun.finished_at, ChainAttempt.created_at, ChainAttempt.completed_at),
        )
        .select_from(TargetDecision)
        .join(EodRun, EodRun.run_id == TargetDecision.run_id)
        .join(ChainAttempt, ChainAttempt.run_id == TargetDecision.run_id)
        .join(ChainDecision, ChainDecision.decision_uid == ChainAttempt.decision_uid)
        .where(
            TargetDecision.run_id.in_(runs),
            TargetDecision.code.in_(codes),
            TargetDecision.decision_date.in_(sessions),
            TargetDecision.decision_date == EodRun.decision_date,
            EodRun.data_date == EodRun.decision_date,
            TargetDecision.code == ChainDecision.code,
            TargetDecision.decision_date == ChainDecision.trade_date,
            ChainDecision.origin == "native",
            ChainDecision.attribution_status == "confirmed",
            ChainAttempt.error_code.is_(None),
            ChainAttempt.completed_at <= now,
            ChainAttempt.created_at <= now,
            ChainDecision.created_at <= now,
            TargetDecision.data_status == "ok",
            EodRun.status == "success",
            EodRun.finished_at <= now,
        )
    )
    marks: Marks = {}
    for day, code, decision_id, run_id, price, basis, finished, available in session.execute(stmt):
        if (
            price is None
            or not price.is_finite()
            or price <= 0
            or basis not in ("raw", "qfq")
            or finished < dt.datetime.combine(day, _CLOSE, tzinfo=CST)
        ):
            continue
        marks[day, code] = {
            "price": price,
            "reference_price": price,
            "outcome_uid": None,
            "basis": basis,
            "run_id": run_id,
            "decision_id": decision_id,
            "available_at": available.astimezone(CST),
        }
    if marks:
        _refine(session, runs, codes, marks, now)
    return marks


def _refine(session: Session, runs: set[int], codes: set[str], marks: Marks, now: dt.datetime) -> None:
    """Use more precise native closes only as corroboration of an existing mark."""
    # Rank by revision before any validity or attempt filter. A visible
    # withdrawal, failed correction or reassignment must supersede the old row.
    latest = (
        select(ChainOutcome.outcome_uid)
        .where(ChainOutcome.created_at <= now)
        .distinct(ChainOutcome.decision_uid, ChainOutcome.horizon_sessions)
        .order_by(ChainOutcome.decision_uid, ChainOutcome.horizon_sessions, ChainOutcome.revision.desc())
    )
    stmt = (
        select(TargetDecision.code, ChainOutcome, DecisionOutcome.details)
        .select_from(ChainOutcome)
        .join(ChainAttempt, ChainAttempt.attempt_id == ChainOutcome.source_attempt_id)
        .join(ChainDecision, ChainDecision.decision_uid == ChainAttempt.decision_uid)
        .join(TargetDecision, TargetDecision.run_id == ChainAttempt.run_id)
        .join(DecisionOutcome, DecisionOutcome.decision_id == TargetDecision.id)
        .where(
            ChainOutcome.outcome_uid.in_(latest),
            ChainOutcome.decision_uid == ChainDecision.decision_uid,
            ChainOutcome.source_kind == "native",
            ChainOutcome.execution_state == "filled",
            ChainOutcome.result_state == "matured",
            ChainOutcome.return_convention == RETURN_CONVENTION_VERSION,
            ChainOutcome.exit_date.in_({day for day, _ in marks}),
            ChainOutcome.expected_maturity_date == ChainOutcome.exit_date,
            ChainOutcome.entry_date > ChainDecision.trade_date,
            ChainOutcome.entry_date <= ChainOutcome.exit_date,
            ChainOutcome.exit_fill > 0,
            ChainOutcome.entry_fill > 0,
            ChainDecision.origin == "native",
            ChainDecision.attribution_status == "confirmed",
            TargetDecision.run_id.in_(runs),
            TargetDecision.code.in_(codes),
            TargetDecision.code == ChainDecision.code,
            TargetDecision.decision_date == ChainDecision.trade_date,
            TargetDecision.decision_state == "allowed",
            TargetDecision.risk_action == "allowed",
            DecisionOutcome.fill_status == "filled",
            DecisionOutcome.return_convention == ChainOutcome.return_convention,
            DecisionOutcome.horizon_sessions == ChainOutcome.horizon_sessions,
            DecisionOutcome.entry_date == ChainOutcome.entry_date,
            DecisionOutcome.exit_date == ChainOutcome.exit_date,
            # The chain's *_fill columns carry the M4 un-slipped references.
            DecisionOutcome.entry_price == ChainOutcome.entry_fill,
            DecisionOutcome.exit_price == ChainOutcome.exit_fill,
        )
        .order_by(ChainOutcome.horizon_sessions, ChainOutcome.outcome_uid)
    )
    for code, outcome, details in session.execute(stmt):
        day = outcome.exit_date
        if day is None or (mark := marks.get((day, code))) is None:
            continue
        available = _verified_at(outcome, details, mark["basis"], now)
        if available is None:
            continue
        price = Decimal(str(outcome.exit_fill))
        reference = mark["reference_price"]
        quantum = _close_comparison_quantum(float(reference))
        if (
            not price.is_finite()
            or price.quantize(quantum, rounding=ROUND_HALF_UP) != reference
            or (mark["outcome_uid"] is not None and mark["price"] != price)
        ):
            # Conflicting same-basis evidence makes the day unusable, even
            # when both precise values round to the same displayed cent.
            del marks[day, code]
        elif mark["outcome_uid"] is None:
            mark.update(price=price, outcome_uid=outcome.outcome_uid, available_at=max(mark["available_at"], available))


def _verified_at(o: ChainOutcome, details: Any, basis: str, now: dt.datetime) -> dt.datetime | None:
    if not o.entry_date or not o.exit_date or not isinstance(details, dict):
        return None
    try:
        collected = dt.datetime.fromisoformat(details["collected_at"])
        evaluated = dt.date.fromisoformat(details["evaluation_as_of"])
    except (KeyError, TypeError, ValueError):
        return None
    window = session_window_ref(o.horizon_sessions, o.entry_date, o.exit_date)
    close = dt.datetime.combine(o.exit_date, _CLOSE, tzinfo=CST)
    if (
        collected.utcoffset() is None
        or not close <= collected <= now
        or not close <= o.created_at <= now
        or not o.exit_date <= evaluated <= collected.astimezone(CST).date()
        or o.evaluation_as_of != evaluated
        or o.source_ref != window
        or details.get("calendar_ref") != window
        or details.get("price_basis_source") != basis
    ):
        return None
    return max(collected, o.created_at).astimezone(CST)


def read_valuation_source(
    session: Session, ledger: Row, *, now: dt.datetime, valid_run_ids: set[int] | None = None
) -> Row:
    """Use the unencoded account and its internal valid_run_ids from this snapshot.

    Missing keys are gaps, not zero prices. Each mark retains its basis so
    callers can refuse a change of price convention for a particular holding.
    """
    if now.utcoffset() is None:
        raise ValueError("valuation cutoff must be timezone-aware")
    now = now.astimezone(CST)
    bought = [r for r in ledger["rows"] if r["buy"] is not None]
    first = min((r["entry_date"] for r in bought), default=now.date())
    last = max([now.date(), *(r["expected_exit"] for r in bought if r["expected_exit"])])
    with session.no_autoflush:
        window = _window(session, first, last, now)
        if not bought:
            return dict(window, sessions=[], closes={})
        codes = {r["code"] for r in bought}
        if valid_run_ids is None:
            valid_run_ids = set()
            _reminders(session, now, valid_run_ids=valid_run_ids)
        # On the very first trading day the previous session is a price
        # anchor for live quotes, never a day in the account trajectory.
        mark_days = window["sessions"]
        if first == now.date() and window["previous_session"] is not None:
            mark_days = [window["previous_session"], *mark_days]
        window["closes"] = _closes(session, valid_run_ids, codes, mark_days, now)
    return window
