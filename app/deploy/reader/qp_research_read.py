"""Authenticated, read-only closing signals and account ledger."""

from __future__ import annotations

import datetime as dt
import logging
from collections.abc import Callable
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from qp.auth.sessions import resolve_session
from qp.config import get_settings
from qp.db import get_engine
from qp.market import trading_calendar as calendar
from qp.models.chain import (
    ChainAttempt,
    ChainBatch,
    ChainDecision,
    ChainState,
    ChainUniverseMember,
)
from qp.models.ops import JobRun
from qp.models.signals import EodRun, RiskSnapshot, TargetDecision
from qp.signals.acceptance import accepted_timer_run
from qp.signals.chain_base import (
    CST,
    natural_batch_key,
    scheduled_run,
    scheduled_run_filter,
)
from qp.signals.data_quality import MACRO_FIELDS, missing_macro, signal_source
from sqlalchemy import select, text
from sqlalchemy.orm import Session

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
Key = tuple[str, str, dt.date]


def session_dates(db: Session, now: dt.datetime) -> tuple[dt.date, dt.date] | None:
    """Do not carry yesterday's candidates through another exchange close."""
    today = now.date()
    state = calendar.day_status(db, today)
    if not state.is_known:
        return None
    closed = (
        today
        if state.is_open and now.time() >= dt.time(15)
        else calendar.previous_open_day(db, today)
    )
    if not closed:
        return None
    following = calendar.next_open_days(db, closed, 1)
    if not following or following[0] < today:
        return None
    if calendar.weekday_gaps(db, start=closed, as_of=following[0]):
        return None
    return closed, following[0]


def signal_keys(row: TargetDecision) -> set[Key] | None:
    signals = row.raw_signals
    if not isinstance(signals, list) or len(signals) != row.raw_trigger_count:
        return None
    keys: set[Key] = set()
    for raw in signals:
        source = signal_source(raw, row.decision_date)
        if source is None:
            return None
        keys.add((row.code, *source))
    return keys


def closing_signals(
    run: EodRun, rows: list[TargetDecision], universe: set[str]
) -> tuple[dict[Key, str], int] | None:
    """Check source coverage and keep the risk decision made by the closing job."""
    if (
        not run.target_count
        or len(rows) != run.target_count
        or len(universe) != run.target_count
        or {r.code for r in rows} != universe
        or run.signal_count != run.blocked_signal_count + run.allowed_signal_count
    ):
        return None
    current: dict[Key, str] = {}
    blocked = blocked_signals = 0
    for row in rows:
        if (
            row.data_status != "ok"
            or row.decision_date != run.decision_date
            or row.run_id != run.run_id
        ):
            return None
        keys = signal_keys(row)
        if keys is None:
            return None
        if not keys:
            if (
                row.decision_state != "no_trigger"
                or row.risk_action != "not_applicable"
            ):
                return None
        elif row.decision_state == row.risk_action == "blocked":
            blocked += 1
            blocked_signals += len(keys)
        elif row.decision_state == row.risk_action == "allowed":
            for key in keys:
                current[key] = row.name or row.code
        else:
            return None
    # The EOD audit counts stored signals; a weekly bar already notified on another
    # day may be omitted from that count and is still a repeat in today's raw rows.
    if (
        run.allowed_signal_count > len(current)
        or run.blocked_signal_count > blocked_signals
    ):
        return None
    return current, blocked


def watchlist(
    current: dict[Key, str], day: dt.date, prior: list[TargetDecision]
) -> list[dict[str, str]]:
    """History only labels repeats. No historic observation is required for display."""
    first = dict.fromkeys(current, day)
    for row in prior:
        if (
            row.decision_state != "allowed"
            or row.risk_action != "allowed"
            or row.data_status != "ok"
        ):
            continue
        for key in signal_keys(row) or ():
            if key in first:
                first[key] = min(first[key], row.decision_date)
    return [
        {
            "code": key[0],
            "kind": key[1],
            "source": key[2].isoformat(),
            "first": first[key].isoformat(),
            "name": current[key],
        }
        for key in sorted(current, key=lambda k: (first[k] != day, k))
    ]


def prior_signals(
    db: Session, current: dict[Key, str], day: dt.date, now: dt.datetime
) -> list[TargetDecision]:
    if not current or (start := min(key[2] for key in current)) >= day:
        return []
    latest = (
        select(EodRun.run_id)
        .where(
            EodRun.decision_date >= start,
            EodRun.decision_date < day,
            EodRun.started_at <= now,
            scheduled_run_filter(cutoff=now),
        )
        .distinct(EodRun.decision_date)
        .order_by(EodRun.decision_date, EodRun.attempt_no.desc(), EodRun.run_id.desc())
        .subquery()
    )
    return list(
        db.scalars(
            select(TargetDecision)
            .join(EodRun, EodRun.run_id == TargetDecision.run_id)
            .join(latest, latest.c.run_id == EodRun.run_id)
            .where(
                TargetDecision.code.in_({key[0] for key in current}),
                TargetDecision.decision_date == EodRun.decision_date,
                TargetDecision.decision_state == "allowed",
                EodRun.status == "success",
                EodRun.data_date == EodRun.decision_date,
                EodRun.finished_at <= now,
                EodRun.failed_count == 0,
                EodRun.target_count == EodRun.evaluated_count,
            )
        )
    )


def quality_status(db: Session, run: EodRun, now: dt.datetime) -> str:
    """The scheduled audit is an independent status, never a release condition."""
    scheduled = dt.datetime.combine(run.decision_date, dt.time(17, 50), tzinfo=CST)
    if now < scheduled:
        return "pending"
    audit = db.scalar(
        select(JobRun)
        .where(
            JobRun.job_name == "signals.acceptance",
            JobRun.trigger == "timer",
            JobRun.started_at >= scheduled,
            JobRun.started_at < scheduled + dt.timedelta(minutes=1),
            JobRun.started_at <= now,
        )
        .order_by(JobRun.started_at.desc(), JobRun.id.desc())
        .limit(1)
    )
    if (
        audit is None
        or audit.status == "running"
        or (audit.finished_at and audit.finished_at > now)
    ):
        return "pending" if now < scheduled + dt.timedelta(minutes=5) else "warning"
    return "ok" if accepted_timer_run(run, audit) else "warning"


def current_rows(
    db: Session, run: EodRun, now: dt.datetime
) -> tuple[list[TargetDecision], set[str]]:
    """Match the actual attempt and its frozen pool, without consulting simulated trades."""
    batch = db.get(ChainBatch, natural_batch_key(run.decision_date))
    if (
        batch is None
        or batch.source != "timer"
        or batch.trade_date != run.decision_date
        or batch.expected_target_count != run.target_count
        or batch.created_at > now
    ):
        return [], set()
    codes = set(
        db.scalars(
            select(ChainUniverseMember.code).where(
                ChainUniverseMember.universe_version == batch.universe_version
            )
        )
    )

    def latest(aspect: str):
        return (
            select(ChainState.state)
            .where(
                ChainState.decision_uid == ChainAttempt.decision_uid,
                ChainState.source_attempt_id == ChainAttempt.attempt_id,
                ChainState.aspect == aspect,
                ChainState.created_at <= now,
                ChainState.observed_at <= now,
            )
            .order_by(ChainState.state_seq.desc())
            .limit(1)
            .correlate(ChainAttempt)
            .scalar_subquery()
        )

    rows = db.execute(
        select(TargetDecision, latest("data"), latest("signal"), latest("risk"))
        .join(ChainAttempt, ChainAttempt.run_id == TargetDecision.run_id)
        .join(ChainDecision, ChainDecision.decision_uid == ChainAttempt.decision_uid)
        .where(
            TargetDecision.run_id == run.run_id,
            ChainDecision.code == TargetDecision.code,
            ChainDecision.trade_date == TargetDecision.decision_date,
            ChainDecision.origin == "native",
            ChainDecision.attribution_status == "confirmed",
            ChainDecision.batch_key == batch.batch_key,
            ChainDecision.universe_version == batch.universe_version,
            ChainAttempt.completed_at <= now,
            ChainAttempt.error_code.is_(None),
        )
    )
    checked = []
    for row, data, signal, risk in rows:
        # Untouched targets have binary "allowed" in the chain but no applicable
        # risk action in the original decision. Require both records to agree.
        expected_signal = "triggered" if row.raw_trigger_count else "not_triggered"
        expected_risk = row.risk_action if row.raw_trigger_count else "allowed"
        if data != "complete" or signal != expected_signal or risk != expected_risk:
            return [], set()
        checked.append(row)
    return checked, codes


def brief(db: Session, now: dt.datetime, *, center: bool = False) -> dict[str, Any]:
    answer: dict[str, Any] = {
        "as_of": now.isoformat(timespec="seconds"),
        "state": "calendar",
        "watch": [],
        "for_day": None,
        "close_day": None,
        "run_id": None,
    }
    dates = session_dates(db, now)
    if not dates:
        return answer
    day, target = dates
    answer.update(
        close_day=day.isoformat(), for_day=target.isoformat(), state="waiting"
    )
    run = scheduled_run(db, day, started_through=now)
    if not run or not run.finished_at or run.finished_at > now:
        return answer
    answer.update(run_id=run.run_id, state="unverified")
    if (
        run.status != "success"
        or run.data_date != day
        or run.failed_count
        or run.evaluated_count != run.target_count
        or not run.target_count
    ):
        return answer
    snapshot = db.scalar(
        select(RiskSnapshot).where(
            RiskSnapshot.run_id == run.run_id,
            RiskSnapshot.decision_at <= run.finished_at,
        )
    )
    if snapshot is None or MACRO_FIELDS <= set(missing_macro(snapshot, now)):
        return answer
    rows, universe = current_rows(db, run, now)
    signals = closing_signals(run, rows, universe)
    if signals is None:
        if any(signal_keys(row) is None for row in rows):
            answer["issue"] = "signal_source"
        return answer
    current, blocked = signals
    answer.update(
        state="ready",
        scanned=run.evaluated_count,
        blocked_count=blocked,
        watch=watchlist(current, day, prior_signals(db, current, day, now)),
        quality=quality_status(db, run, now),
    )
    if center:
        answer["risk"] = snapshot.level
        answer["macro_incomplete"] = bool(missing_macro(snapshot, now))
        try:
            from decision_market import market

            answer["market"] = market(db, now, day)
        except Exception:
            # Optional evidence must not suppress a verified ETF brief.
            logging.getLogger(__name__).exception("Decision market unavailable")
            answer["market"] = None
    return answer


def _read(
    request: Request, report: Callable[[Session, dt.datetime], dict[str, Any]]
) -> JSONResponse:
    cookie = request.cookies.get(get_settings().cookie_name)
    if not cookie:
        raise HTTPException(401)
    # Read a single snapshot. Even the existing last_seen_at mutation is discarded.
    with Session(get_engine(), autoflush=False) as db:
        db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        if resolve_session(db, cookie) is None:
            raise HTTPException(401)
        db.expunge_all()
        result = report(db, dt.datetime.now(CST))
    return JSONResponse(
        jsonable_encoder(result), headers={"Cache-Control": "private, no-store"}
    )


@app.get("/session")
def session_view(request: Request, center: bool = False) -> JSONResponse:
    if center:
        return _read(request, lambda db, now: brief(db, now, center=True))
    return _read(request, brief)


def ledger(db: Session, now: dt.datetime) -> dict[str, Any]:
    # A missing ledger dependency during an upgrade must not affect /session.
    from qp.signals.valuation import account_inputs, value_account

    result, window = account_inputs(db, now)
    if window is not None:
        result["valuation"] = value_account(result, window, now=now)
    return result


@app.get("/ledger")
def ledger_view(request: Request) -> JSONResponse:
    return _read(request, ledger)
