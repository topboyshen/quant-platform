"""Weekly scheduled decisions and simulated returns on risk-blocked entries."""

from __future__ import annotations

import datetime as dt
import math
from bisect import bisect_right
from itertools import groupby
from statistics import mean
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from qp.market.trading_calendar import list_open_days
from qp.models.signals import EodRun, RiskSnapshot, ShadowOutcome, ShadowSignal
from qp.signals.chain_base import scheduled_run_ids
from qp.signals.chain_read import day_end, decision_rows, display_risk_action
from qp.signals.entry_basis import entry_conflict
from qp.signals.go_live_gate import MACRO_FIELDS, _missing_macro
from qp.signals.macro import CRUDE_OIL_BLOCK, US10Y_BLOCK, VIX_CRITICAL
from qp.signals.outcome_explain import explain_shadow_outcome
from qp.signals.outcomes import HORIZONS
from qp.signals.shadow import _sample_calendar, active_sample_ids

HORIZON = 20


def _block_reason(snapshot: RiskSnapshot | None, cutoff: dt.datetime) -> str:
    if snapshot is None or snapshot.values.get("override"):
        return "other"
    missing = _missing_macro(snapshot, cutoff)
    values = snapshot.values
    if snapshot.level == "critical" and "vix" not in missing and values["vix"] > VIX_CRITICAL:
        return "vix"
    if (
        snapshot.level in ("warning", "unavailable")
        and MACRO_FIELDS <= set(snapshot.missing_fields or [])
        and all(values.get(field) is None for field in MACRO_FIELDS)
    ):
        return "macro_missing"
    if snapshot.level == "growth_blocked" and (
        ("us_10y" not in missing and values["us_10y"] >= US10Y_BLOCK)
        or ("crude_oil" not in missing and values["crude_oil"] > CRUDE_OIL_BLOCK)
    ):
        return "growth_risk"
    return "other"


def _block_reasons(session: Session, blocked: list[dict[str, Any]], cutoff: dt.datetime) -> dict[str, int]:
    counts = dict.fromkeys(("vix", "macro_missing", "growth_risk", "other"), 0)
    if blocked:
        snapshots = {
            row.run_id: row
            for row in session.scalars(
                select(RiskSnapshot).where(
                    RiskSnapshot.run_id.in_({row["run_id"] for row in blocked}),
                    RiskSnapshot.decision_at < cutoff,
                )
            )
        }
        for row in blocked:
            counts[_block_reason(snapshots.get(row["run_id"]), cutoff)] += 1
    return counts


def _shadow_review(session: Session, blocked: list[dict[str, Any]], start: dt.date, as_of: dt.date) -> dict[str, Any]:
    # Start from blocked decisions so missing shadow copies still count as gaps.
    calendar = _sample_calendar(session, (row["trade_date"] for row in blocked), as_of)
    due = {}
    unresolved_dates = []
    for row in blocked:
        decision_day = row["trade_date"]
        window = calendar.windows[decision_day]
        if window is None:
            # Even a gap-filled calendar cannot contain 20 sessions in fewer than 20 days.
            if (as_of - decision_day).days >= HORIZON:
                unresolved_dates.append(decision_day)
        elif len(window) >= HORIZON and window[HORIZON - 1] >= start:
            due[row["decision_id"]] = (row["run_id"], window[0], window[HORIZON - 1])
    unknown_calendar = 0
    if unresolved_dates:
        before_start = list_open_days(session, start=min(unresolved_dates), end=start - dt.timedelta(days=1))
        # If 20 already-proven sessions preceded this week, adding any missing
        # sessions can only move the exit even earlier.
        unknown_calendar = sum(
            len(before_start) - bisect_right(before_start, day) < HORIZON for day in unresolved_dates
        )

    cutoff = day_end(as_of)
    filled: list[tuple[float, float]] = []
    missing, unfilled, uncertain = len(due), 0, 0
    if due:
        samples = active_sample_ids(run_ids=sorted({run_id for run_id, _, _ in due.values()}))
        outcomes = session.execute(
            select(ShadowSignal, ShadowOutcome)
            .join(ShadowOutcome, ShadowOutcome.shadow_id == ShadowSignal.id)
            .where(
                ShadowSignal.id.in_(samples),
                ShadowSignal.source_decision_id.in_(due),
                ShadowSignal.recorded_at < cutoff,
                ShadowOutcome.created_at < cutoff,
                ShadowOutcome.horizon_sessions.in_(HORIZONS),
                ShadowOutcome.horizon_sessions <= HORIZON,
                (ShadowOutcome.details["evaluation_as_of"].astext <= as_of.isoformat())
                | (ShadowOutcome.details["evaluation_as_of"].astext.is_(None)),
            )
            .order_by(ShadowSignal.id)
        )
        for sample, group in groupby(outcomes, key=lambda row: row[0]):
            # A visible shorter horizon can disprove the same entry, but cannot
            # stand in for the T+20 result or reveal a later correction.
            history = {row.horizon_sessions: row for _, row in group}
            outcome = history.get(HORIZON)
            if outcome is None:
                continue
            missing -= 1
            if entry_conflict(history.values()):
                uncertain += 1
                continue
            _, entry, exit_day = due[sample.source_decision_id]
            explanation = explain_shadow_outcome(outcome, sample)
            if (outcome.entry_date is not None and outcome.entry_date != entry) or (
                outcome.exit_date is not None and outcome.exit_date != exit_day
            ):
                uncertain += 1
            elif explanation["reason_class"] == "price_basis_conflict" or explanation["price_basis"] == "conflict":
                uncertain += 1
            elif outcome.fill_status == "unfilled":
                unfilled += 1
            elif (
                outcome.entry_date == entry
                and outcome.exit_date == exit_day
                and explanation["computed"]
                and outcome.net_return is not None
                and outcome.excess_return is not None
                and math.isfinite(outcome.excess_return)
            ):
                filled.append((float(outcome.net_return), float(outcome.excess_return)))
            else:
                uncertain += 1
    return {
        "due": len(due),
        "filled": len(filled),
        "positive": sum(net > 0 for net, _ in filled),
        "negative": sum(net < 0 for net, _ in filled),
        "unfilled": unfilled,
        "uncertain": uncertain,
        "missing": missing,
        "unknown_calendar": unknown_calendar,
        "avg_net_return": mean(net for net, _ in filled) if filled else None,
        "avg_excess_return": mean(excess for _, excess in filled) if filled else None,
    }


def build(session: Session, *, start: dt.date, end: dt.date) -> dict[str, Any]:
    """Summarize activity and T+20 maturities for the Shanghai dates in [start, end)."""
    if end <= start:
        raise ValueError("weekly review end must follow start")
    as_of = end - dt.timedelta(days=1)
    cutoff = day_end(as_of)
    # Use the same operational attempt as the shadow collector. A superseded
    # success must not supply returns when the authoritative attempt failed.
    run_ids = list(session.scalars(scheduled_run_ids(as_of, cutoff=cutoff).where(EodRun.started_at < cutoff)))
    rows = decision_rows(session, horizon=HORIZON, as_of=as_of, natural_only=True, run_ids=run_ids)
    decisions = [row for row in rows if row["decision_id"] is not None and row["run_status"] in ("success", "partial")]
    activity = [row for row in decisions if row["trade_date"] >= start]
    blocked = [row for row in decisions if row["decision_state"] == "blocked" and display_risk_action(row) == "blocked"]
    blocked_this_week = [row for row in blocked if row["trade_date"] >= start]
    return {
        "start": start.isoformat(),
        "end": as_of.isoformat(),
        "decisions": len(activity),
        "session_days": len({row["trade_date"] for row in activity}),
        "triggered": sum(row["signal_state"] == "triggered" for row in activity),
        "blocked": len(blocked_this_week),
        "blocked_reasons": _block_reasons(session, blocked_this_week, cutoff),
        "allowed": sum(
            row["decision_state"] == "allowed" and display_risk_action(row) == "allowed" for row in activity
        ),
        "data_failed": sum(row["data_status"] == "failed" for row in activity),
        "shadow": _shadow_review(session, blocked, start, as_of),
    }
