"""Read-only ETF record-chain API: snapshot envelope, decisions and one decision's full trail."""

from __future__ import annotations

import datetime as dt
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from qp.api.main import Principal, get_db, require_auth, require_scope
from qp.models.chain import (
    ChainAttempt,
    ChainDecision,
    ChainEligibility,
    ChainEvidenceLink,
    ChainOutcome,
    ChainSnapshot,
    ChainState,
)
from qp.models.signals import EodRun, TargetDecision, TrendSignal
from qp.signals import chain_read
from qp.signals.chain_base import HORIZONS
from qp.signals.chain_snapshot import latest_snapshot, snapshot_decisions

router = APIRouter(prefix="/api/signals", dependencies=[Depends(require_scope("signals:read"))])


def _iso(value: Any) -> Any:
    return value.isoformat() if isinstance(value, (dt.date, dt.datetime)) else value


def _num(value: Any) -> float | None:
    return float(value) if value is not None else None


def _legacy_evidence(db: Session, decision: ChainDecision, evidence: list[ChainEvidenceLink]) -> dict[str, Any]:
    """Expand a decision's db_row evidence into the legacy signal detail.

    The chain snapshot stays light: this lookup happens only on the single
    decision detail endpoint, reads ``target_decision``/``trend_signal``
    read-only, and is labelled as legacy evidence rather than chain payload.
    """
    link = next((item for item in evidence if item.sidecar_kind == "db_row"), None)
    if link is None:
        return {
            "available": False,
            "reason": "no_db_row_evidence",
            "source": "legacy_target_decision",
            "chain_native": False,
        }
    detail = link.detail or {}
    run_id = detail.get("run_id")
    code = detail.get("code") or decision.code
    if run_id is None:
        return {
            "available": False,
            "reason": "evidence_missing_run_id",
            "source": "legacy_target_decision",
            "chain_native": False,
            "link_id": link.link_id,
        }
    row = db.scalar(select(TargetDecision).where(TargetDecision.run_id == int(run_id), TargetDecision.code == code))
    if row is None:
        return {
            "available": False,
            "reason": "target_decision_missing",
            "source": "legacy_target_decision",
            "chain_native": False,
            "link_id": link.link_id,
            "run_id": int(run_id),
            "db_state": link.db_state,
            "sidecar_state": link.sidecar_state,
        }
    # TrendSignal has no run_id. With more than one attempt only the raw
    # signals on the bound TargetDecision are attributable to this run.
    signals = []
    if db.scalar(select(func.count()).select_from(EodRun).where(EodRun.decision_date == row.decision_date)) == 1:
        signals = list(
            db.scalars(
                select(TrendSignal)
                .where(TrendSignal.decision_date == row.decision_date, TrendSignal.code == code)
                .order_by(TrendSignal.signal_type)
            )
        )
    return {
        "available": True,
        "source": "legacy_target_decision",
        "chain_native": False,
        "link_id": link.link_id,
        "run_id": int(run_id),
        "code": code,
        "decision_date": row.decision_date,
        "reference_close": _num(row.reference_close),
        "decision_state": row.decision_state,
        "risk_action": row.risk_action,
        "raw_trigger_count": row.raw_trigger_count,
        "raw_signals": row.raw_signals or [],
        "db_state": link.db_state,
        "sidecar_state": link.sidecar_state,
        "verified": link.sidecar_state == "verified",
        "signals": [
            {
                "signal_type": s.signal_type,
                "period": s.period,
                "data_date": s.data_date,
                "title": s.title,
                "detail": s.detail,
                "confidence": _num(s.confidence),
            }
            for s in signals
        ],
    }


@router.get("/chain/snapshot")
def chain_snapshot(
    date: dt.date | None = None, p: Principal = Depends(require_auth), db: Session = Depends(get_db)
) -> dict[str, Any]:
    row = latest_snapshot(db, date)
    if row is None:
        raise HTTPException(status_code=404, detail="no snapshot")
    return {
        "snapshot_id": row.snapshot_id,
        "digest": row.digest,
        "business_date": row.business_date,
        "cutoff_at": row.cutoff_at,
        "generated_at": row.generated_at,
        "protocol_version": row.protocol_version,
        "generator_version": row.generator_version,
        "status": (row.body or {}).get("status"),
        "body": row.body,
    }


@router.get("/chain/window")
def chain_window(
    end: dt.date | None = None,
    sessions: int = Query(5, ge=1, le=30),
    start: dt.date | None = None,
    p: Principal = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Per-day PASS/FAIL table for the first native record-chain sessions."""
    from qp.signals import chain_window as window

    return window.report(db, end=end, sessions=sessions, start=start)


def _selected_snapshot(db: Session, day: dt.date | None, snapshot_id: str | None) -> ChainSnapshot | None:
    if snapshot_id is None:
        return latest_snapshot(db, day)
    snapshot = db.get(ChainSnapshot, snapshot_id)
    if snapshot is None or (day is not None and snapshot.business_date != day):
        raise HTTPException(status_code=404, detail="unknown snapshot for this date")
    return snapshot


def _decision_row(decision: dict[str, Any], snapshot: ChainSnapshot | None) -> dict[str, Any]:
    """Apply the same evidence checks to the listing and the selected detail attempt."""
    fields = (
        "decision_uid",
        "attempt_id",
        "code",
        "name",
        "origin",
        "data_state",
        "signal_state",
        "risk_state",
        "verdict",
        "execution_state",
        "result_state",
        "expected_maturity_date",
    )
    row = {key: _iso(decision[key]) for key in fields}
    row["snapshot_id"] = snapshot.snapshot_id if snapshot else None
    row["eligibility_reason"] = decision["reason_code"]
    if chain_read.unverified_native_fill(decision):
        row.update(execution_state="unverified", result_state=None)
    if decision["signal_state_source"] != "chain":
        row["signal_state"] = None
    row["risk_state"] = chain_read.display_risk_action(decision)
    return row


@router.get("/chain/decisions")
def chain_decisions(
    date: dt.date | None = None,
    state: str | None = None,
    eligibility: str | None = None,
    limit: int = Query(200, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    p: Principal = Depends(require_auth),
    db: Session = Depends(get_db),
    snapshot_id: str | None = None,
) -> dict[str, Any]:
    snapshot = _selected_snapshot(db, date, snapshot_id)
    if snapshot is not None:
        business_date = snapshot.business_date
        decisions = snapshot_decisions(db, snapshot, live_outcomes=True)
    elif date is not None:
        # An explicit date is also a supported inspection path before publication.
        business_date = date
        decisions = chain_read.decision_rows(db, horizon=max(HORIZONS), start=date, end=date)
    else:
        raise HTTPException(status_code=404, detail="no snapshot")
    rows = []
    for decision in decisions:
        row = _decision_row(decision, snapshot)
        if eligibility and row["verdict"] != eligibility:
            continue
        if state and state not in (row["data_state"], row["signal_state"], row["risk_state"]):
            continue
        rows.append(row)
    rows.sort(key=lambda item: (item["code"], item["decision_uid"]))
    return {"business_date": business_date, "total": len(rows), "rows": rows[offset : offset + limit]}


@router.get("/chain/decision/{decision_uid}")
def chain_decision(
    decision_uid: str,
    p: Principal = Depends(require_auth),
    db: Session = Depends(get_db),
    snapshot_id: str | None = None,
) -> dict[str, Any]:
    decision = db.get(ChainDecision, decision_uid)
    if decision is None:
        raise HTTPException(status_code=404, detail="unknown decision")
    attempts = list(
        db.scalars(
            select(ChainAttempt).where(ChainAttempt.decision_uid == decision_uid).order_by(ChainAttempt.created_at)
        )
    )
    states = list(
        db.scalars(
            select(ChainState)
            .where(ChainState.decision_uid == decision_uid)
            .order_by(ChainState.aspect, ChainState.state_seq)
        )
    )
    outcomes = list(
        db.scalars(
            select(ChainOutcome)
            .where(ChainOutcome.decision_uid == decision_uid)
            .order_by(ChainOutcome.horizon_sessions, ChainOutcome.revision)
        )
    )
    eligibility = list(
        db.scalars(
            select(ChainEligibility)
            .where(ChainEligibility.decision_uid == decision_uid)
            .order_by(ChainEligibility.evaluation_seq)
        )
    )
    evidence = list(
        db.scalars(
            select(ChainEvidenceLink)
            .where(ChainEvidenceLink.owner_kind == "decision", ChainEvidenceLink.owner_id == decision_uid)
            .order_by(ChainEvidenceLink.checked_at.desc())
        )
    )
    snapshot = _selected_snapshot(db, decision.trade_date, snapshot_id)
    if snapshot is not None and (snapshot_id is not None or decision.batch_key in snapshot.batch_keys):
        # A publication fixes the attempt. Its settlement may arrive after the list was read.
        rows = snapshot_decisions(db, snapshot, live_outcomes=True)
    else:
        # Unsnapshotted callers still inspect the canonical attempt for this date.
        snapshot = None
        rows = chain_read.decision_rows(db, horizon=max(HORIZONS), start=decision.trade_date, end=decision.trade_date)
    selected = next((r for r in rows if r["decision_uid"] == decision_uid), None)
    if snapshot_id is not None and selected is None:
        raise HTTPException(status_code=404, detail="decision is not in this snapshot")
    bound_evidence = evidence
    if decision.origin == "native":
        bound_evidence = [
            link for link in evidence if selected and (link.detail or {}).get("run_id") == selected["run_id"]
        ]
    legacy_evidence = _legacy_evidence(db, decision, bound_evidence)
    return {
        "selected": _decision_row(selected, snapshot) if selected else None,
        "decision": {
            "decision_uid": decision.decision_uid,
            "trade_date": decision.trade_date,
            "code": decision.code,
            "name": decision.name,
            "batch_key": decision.batch_key,
            "rule_version": decision.rule_version,
            "universe_version": decision.universe_version,
            "origin": decision.origin,
            "created_at": decision.created_at,
        },
        "attempts": [
            {
                "attempt_id": a.attempt_id,
                "run_id": a.run_id,
                "started_at": a.started_at,
                "completed_at": a.completed_at,
                "error_code": a.error_code,
            }
            for a in attempts
        ],
        "states": [
            {
                "aspect": s.aspect,
                "source_attempt_id": s.source_attempt_id,
                "state": s.state,
                "reason_code": s.reason_code,
                "state_seq": s.state_seq,
                "observed_at": s.observed_at,
                "basis": s.basis,
            }
            for s in states
        ],
        "outcomes": [
            {
                "horizon_sessions": o.horizon_sessions,
                "source_attempt_id": o.source_attempt_id,
                "revision": o.revision,
                "execution_state": o.execution_state,
                "result_state": o.result_state,
                "expected_maturity_date": o.expected_maturity_date,
                "entry_date": o.entry_date,
                "exit_date": o.exit_date,
                "net_return": float(o.net_return) if o.net_return is not None else None,
                "revision_reason": o.revision_reason,
            }
            for o in outcomes
        ],
        "eligibility": [
            {
                "verdict": e.verdict,
                "reason_code": e.reason_code,
                "policy_version": e.policy_version,
                "evaluation_seq": e.evaluation_seq,
                "evaluated_at": e.evaluated_at,
                "reason_detail": e.reason_detail,
            }
            for e in eligibility
        ],
        "evidence": [
            {
                "link_id": e.link_id,
                "sidecar_kind": e.sidecar_kind,
                "sidecar_path": e.sidecar_path,
                "expected_sha256": e.expected_sha256,
                "observed_sha256": e.observed_sha256,
                "db_state": e.db_state,
                "sidecar_state": e.sidecar_state,
                "checked_at": e.checked_at,
                "detail": e.detail,
            }
            for e in evidence
        ],
        "legacy_evidence": legacy_evidence,
    }


@router.get("/chain/attribution")
def chain_attribution(
    horizon: int = 20,
    start: dt.date | None = None,
    end: dt.date | None = None,
    as_of: dt.date | None = None,
    group_by: str = "eligibility,sector,signal_type",
    p: Principal = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Read-only performance attribution for matured chain outcomes."""
    from qp.signals import attribution

    try:
        return attribution.report(db, horizon=horizon, start=start, end=end, group_by=group_by, as_of=as_of)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
