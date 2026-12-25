"""Compare the recorded entry evidence across filled horizons of one decision."""

from __future__ import annotations

import datetime as dt
from collections import defaultdict
from collections.abc import Iterable, Mapping
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from itertools import groupby
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from qp.models.chain import ChainOutcome
from qp.models.signals import DecisionOutcome, TargetDecision
from qp.signals.chain_base import scheduled_run_ids


def _price(value: object) -> Decimal | None:
    if isinstance(value, bool) or not isinstance(value, (int, float, str, Decimal)):
        return None
    try:
        price = Decimal(str(value))
    except InvalidOperation:
        return None
    return price if price.is_finite() and price > 0 else None


def entry_state(status: str | None, reason: str | None) -> str | None:
    """Infer purchase state from the recorded reason, not just the exit outcome."""
    if status == "filled" or reason == "limit_down_no_executable_liquidity":
        return "entered"
    if status == "unfilled" and (
        reason
        in ("limit_up_no_executable_liquidity", "suspended_or_no_next_session_bar", "notional_below_one_board_lot")
        or (reason or "").startswith("entry_bar_invalid:")
    ):
        return "not_entered"
    if reason in ("queue_uncertain", "price_basis_conflict", "decision_reference_close_missing"):
        return "uncertain"
    return None


def entry_conflict(rows: Iterable[Any]) -> bool:
    """Compare one purchase across horizons, including rejected orders with no price.

    Chain revisions store both uncertain and rejected purchases as unfilled.
    An exit failure alone says nothing about entry, except that a sealed
    limit-down exit proves the position was held.
    """
    dates, prices, states = set(), set(), set()
    for row in rows:
        if isinstance(row, Mapping):
            date = row.get("entry_date")
            price = row.get("entry_price", row.get("entry_fill"))
            status = row.get("fill_status", row.get("execution_state"))
            reason = row.get("fill_reason") or row.get("invalid_reason")
        elif isinstance(row, ChainOutcome):
            date, price = row.entry_date, row.entry_fill
            status, reason = row.execution_state, row.fill_reason or row.invalid_reason
        else:
            date, price, status, reason = row.entry_date, row.entry_price, row.fill_status, row.fill_reason
        if date is not None:
            dates.add(str(date))
        if price is not None:
            parsed = _price(price)
            if parsed is None:
                return True
            prices.add(parsed.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP))
        state = entry_state(status, reason)
        if state is not None:
            states.add(state)
    return len(dates) > 1 or len(prices) > 1 or len(states) > 1


def conflicting_decision_ids(
    session: Session,
    *,
    as_of: dt.date,
    start: dt.date | None = None,
    scheduled_only: bool = False,
    decision_date: dt.date | None = None,
) -> list[int]:
    """Audit allowed entries independently of the due queue and its limit.

    This checks current stored evidence for the selected business dates, as
    opposed to the historical snapshot used by the gate and watchdog.
    A correction supersedes its original horizon only for the same decision
    and canonical attempt. Pending or expired rows have no purchase evidence.
    """
    eligible = select(TargetDecision.id).where(
        TargetDecision.decision_state == "allowed",
        TargetDecision.decision_date < as_of,
    )
    if start is not None:
        eligible = eligible.where(TargetDecision.decision_date >= start)
    if decision_date is not None:
        eligible = eligible.where(TargetDecision.decision_date == decision_date)
    if scheduled_only:
        eligible = eligible.where(TargetDecision.run_id.in_(scheduled_run_ids(as_of)))
    ids = list(session.scalars(eligible))
    if not ids:
        return []
    # Select the effective horizon before grouping. A migrated mirror must
    # never override a native revision or another attempt's source evidence.
    rows = session.execute(
        text("""
        WITH evidence AS (
            SELECT decision_id, horizon_sessions, entry_date, entry_price, fill_status, fill_reason, 0 AS priority
            FROM signals.decision_outcome WHERE decision_id = ANY(:ids)
            UNION ALL
            SELECT td.id, o.horizon_sessions, o.entry_date, o.entry_fill, o.execution_state,
                   coalesce(o.fill_reason, o.invalid_reason), CASE WHEN d.origin='native' THEN 2 ELSE 1 END
            FROM signals.chain_decision_current_outcome o
            JOIN signals.chain_decision d USING (decision_uid)
            JOIN signals.chain_decision_canonical_attempt c USING (decision_uid)
            JOIN signals.target_decision td ON td.run_id = c.run_id AND td.code = d.code AND td.decision_date = d.trade_date
            WHERE td.id = ANY(:ids) AND o.execution_state IN ('filled','unfilled')
              AND d.attribution_status='confirmed'
              AND o.source_attempt_id = c.attempt_id
        )
        SELECT DISTINCT ON (decision_id, horizon_sessions) *
        FROM evidence ORDER BY decision_id, horizon_sessions, priority DESC
    """),
        {"ids": ids},
    ).mappings()
    return [ident for ident, group in groupby(rows, key=lambda row: row["decision_id"]) if entry_conflict(group)]


def entry_gaps(rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "decision_id": row["decision_id"],
            "horizon": row["horizon_sessions"],
            "date": row["entry_date"].isoformat(),
            "sides": ["entry"],
            "reason": "target_entry_conflict",
        }
        for row in rows
    ]


def page_entry_basis(session: Session, outcomes: Iterable[DecisionOutcome]) -> dict[int, dict[str, Any]]:
    """A page can split horizons. Read its missing siblings in a single query."""
    siblings: dict[int, list[DecisionOutcome]] = defaultdict(list)
    page_ids = []
    for outcome in outcomes:
        siblings[outcome.decision_id].append(outcome)
        page_ids.append(outcome.id)
    if siblings:
        remaining = select(DecisionOutcome).where(
            DecisionOutcome.decision_id.in_(siblings.keys()), DecisionOutcome.id.not_in(page_ids)
        )
        for sibling in session.scalars(remaining):
            siblings[sibling.decision_id].append(sibling)
    return {decision_id: compare_entry_basis(group) for decision_id, group in siblings.items()}


def compare_entry_basis(rows: Iterable[DecisionOutcome]) -> dict[str, Any]:
    rows = list(rows)
    filled = sorted((row for row in rows if row.fill_status == "filled"), key=lambda row: row.horizon_sessions)
    horizons = [row.horizon_sessions for row in filled]
    fields: dict[str, dict[int, str | Decimal | None]] = {"entry_date": {}, "entry_open": {}, "entry_fill": {}}
    for row in filled:
        horizon = row.horizon_sessions
        details = row.details if isinstance(row.details, dict) else {}
        fields["entry_date"][horizon] = row.entry_date.isoformat() if row.entry_date is not None else None
        # entry_price alone does not identify both the raw open and the fill.
        # Historical records without the named evidence stay incomplete.
        for field in ("entry_open", "entry_fill"):
            fields[field][horizon] = _price(details.get(field))

    conflicts = []
    complete = len(horizons) >= 2
    for field, values in fields.items():
        known = set(values.values())
        if None in known:
            complete = False
            known.remove(None)
        if len(known) > 1:
            conflicts.append(
                {
                    "field": field,
                    "values_by_horizon": {
                        str(h): str(value) if value is not None else None for h, value in values.items()
                    },
                }
            )
    if not conflicts and entry_conflict(rows):
        horizons = sorted(row.horizon_sessions for row in rows)
        labels = {"entered": "已买入", "not_entered": "未买入", "uncertain": "待核"}
        evidence = {}
        for row in rows:
            state = labels.get(entry_state(row.fill_status, row.fill_reason) or "", "依据不足")
            evidence[str(row.horizon_sessions)] = f"{state} {row.entry_date or '—'} {row.entry_price or '—'}"
        conflicts.append({"field": "entry_evidence", "values_by_horizon": evidence})
    status = "conflict" if conflicts else "consistent" if complete else "insufficient"
    return {"status": status, "horizons": horizons, "conflicts": conflicts}
