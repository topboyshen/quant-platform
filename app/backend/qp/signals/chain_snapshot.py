"""ETF record chain snapshot assembly and cumulative verification progress (M10).

Reads existing append-only facts and stores only the deterministic snapshot
envelope plus its expandable items.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from qp.models.chain import (
    ChainBatch,
    ChainSnapshot,
    ChainSnapshotItem,
    ChainUniverseMember,
)
from qp.models.signals import EodRun
from qp.signals import chain_read
from qp.signals.chain_base import (
    CST,
    ELIGIBILITY_POLICY,
    ENGINE_VERSION,
    HORIZONS,
    PROTOCOL_VERSION,
    SAMPLE_THRESHOLD,
    canonical_json,
    sha256_hex,
)

SAMPLE_BUCKETS = (
    "waiting_maturity",
    "qualified_matured",
    "historical_excluded",
    "other_excluded",
    "attribution_pending",
    "expired_uncollected",
    "invalid",
)


def _latest(rows: Iterable[Any], key, order) -> dict[Any, Any]:
    best: dict[Any, Any] = {}
    for row in rows:
        slot = key(row)
        if slot not in best or order(row) > order(best[slot]):
            best[slot] = row
    return best


def _scheduled_decisions(session: Session, day: dt.date) -> list[dict[str, Any]]:
    # The current EOD batch may be registered late (e.g. after a retry).
    # Its T+20 result can never be due on the decision date itself.
    return chain_read.decision_rows(session, horizon=max(HORIZONS), start=day, end=day, natural_only=True)


def _cumulative_progress(
    session: Session, cutoff: dt.datetime, *, today: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    """Count today's admitted batch and earlier eligible decisions visible at cutoff."""
    day = cutoff.astimezone(CST).date()
    if today is None:
        today = _scheduled_decisions(session, day)
    rows = [
        row
        for row in chain_read.decision_rows(
            session, horizon=max(HORIZONS), end=day - dt.timedelta(days=1), cutoff_at=cutoff, eligible_only=True
        )
        if row["batch_source"] in ("timer", "legacy")
    ]
    rows.extend(row for row in today if row["verdict"] == "eligible")
    matured = waiting = expired = invalid = legacy = 0
    next_maturity: dt.date | None = None
    last_eligible: dt.date | None = None
    for row in rows:
        if last_eligible is None or row["trade_date"] > last_eligible:
            last_eligible = row["trade_date"]
        if row["origin"] == "migrated_v1":
            legacy += 1
        result = "pending_maturity" if row["trade_date"] == day else row["result_state"]
        expected = row["expected_maturity_date"]
        if result == "matured" and row["execution_state"] == "filled" and not chain_read.unverified_native_fill(row):
            matured += 1
        elif result == "expired_uncollected":
            expired += 1
        elif result in (None, "pending_maturity"):
            if expected is not None and expected < day:
                expired += 1
                continue
            waiting += 1
            if expected is not None and (next_maturity is None or expected < next_maturity):
                next_maturity = expected
        else:
            invalid += 1
    if matured >= SAMPLE_THRESHOLD:
        stall = "threshold_met"
    elif expired:
        stall = "expired_uncollected"
    elif waiting:
        stall = "waiting_maturity"
    else:
        stall = "no_admitted"
    return {
        "scope": "cumulative",
        "matured": matured,
        "waiting": waiting,
        "expired_uncollected": expired,
        "invalid": invalid,
        "eligible_total": len(rows),
        "legacy_eligible": legacy,
        "threshold": SAMPLE_THRESHOLD,
        "primary_horizon_sessions": max(HORIZONS),
        "last_new_eligible_date": last_eligible.isoformat() if last_eligible else None,
        "next_expected_maturity": next_maturity.isoformat() if next_maturity else None,
        "stall_code": stall,
    }


def _snapshot_body(
    session: Session, business_date: dt.date, batch: ChainBatch, cutoff: dt.datetime
) -> tuple[dict[str, Any], list[tuple[str, str, str | None, str | None]]]:
    """Assemble the deterministic snapshot body plus its expandable items."""
    decisions = [
        row
        for row in _scheduled_decisions(session, business_date)
        if row["batch_key"] == batch.batch_key and row["universe_version"] == batch.universe_version
    ]
    members = list(
        session.scalars(
            select(ChainUniverseMember).where(ChainUniverseMember.universe_version == batch.universe_version)
        )
    )
    run_ids = sorted({row["run_id"] for row in decisions})
    finished = list(session.scalars(select(EodRun.finished_at).where(EodRun.run_id.in_(run_ids))))
    terminal = bool(run_ids) and len(finished) == len(run_ids) and all(finished)

    funnel = {"checked": len(members), "triggered": 0, "risk_blocked": 0, "risk_allowed": 0, "admitted": 0}
    sample = {bucket: 0 for bucket in SAMPLE_BUCKETS}
    items: list[tuple[str, str, str | None, str | None]] = []
    uid_by_code = {d["code"]: d["decision_uid"] for d in decisions}
    for member in members:
        items.append(("funnel", "checked", uid_by_code.get(member.code), member.code))

    without_eligibility = 0
    matured_without_result = 0
    for decision in decisions:
        uid, code = decision["decision_uid"], decision["code"]
        triggered = decision["signal_state_source"] == "chain" and decision["signal_state"] == "triggered"
        allowed = decision["risk_state_source"] == "chain" and decision["risk_state"] == "allowed"
        verdict = decision["verdict"]
        if triggered:
            funnel["triggered"] += 1
            items.append(("funnel", "triggered", uid, code))
            if allowed:
                funnel["risk_allowed"] += 1
                items.append(("funnel", "risk_allowed", uid, code))
            else:
                funnel["risk_blocked"] += 1
                items.append(("funnel", "risk_blocked", uid, code))
        if verdict is None:
            if triggered:
                without_eligibility += 1
                items.append(("loss", "signal_decisions_without_eligibility", uid, code))
                if allowed:
                    sample["attribution_pending"] += 1
                    items.append(("sample", "attribution_pending", uid, code))
            continue
        if not (triggered and allowed):
            continue
        if verdict == "eligible":
            funnel["admitted"] += 1
            items.append(("funnel", "admitted", uid, code))
            bucket = "waiting_maturity"
            expected = decision["expected_maturity_date"]
            if expected is not None and expected < business_date:
                matured_without_result += 1
        elif verdict == "excluded":
            bucket = (
                "historical_excluded"
                if decision["origin"] == "migrated_v1" and decision["reason_code"] == "run_incomplete"
                else "other_excluded"
            )
        else:
            bucket = "attribution_pending"
        sample[bucket] += 1
        items.append(("sample", bucket, uid, code))

    loss = {
        "universe_members_without_decision": max(0, len(members) - len(decisions)),
        "signal_decisions_without_eligibility": without_eligibility,
        "matured_without_result": matured_without_result,
    }
    for member in members:
        if member.code not in uid_by_code:
            items.append(("loss", "universe_members_without_decision", None, member.code))

    body = {
        "business_date": business_date.isoformat(),
        "protocol_version": PROTOCOL_VERSION,
        "cutoff_at": cutoff.isoformat(),
        "eligibility_policy_version": ELIGIBILITY_POLICY,
        "universe_version": batch.universe_version,
        "batch_keys": [batch.batch_key],
        "eod_run_ids": run_ids,
        "status": "complete" if terminal else "incomplete",
        "funnel": funnel,
        "sample": sample,
        "progress": _cumulative_progress(session, cutoff, today=decisions),
        "loss": loss,
    }
    return body, items


def build_snapshot(
    session: Session,
    *,
    business_date: dt.date,
    now: dt.datetime | None = None,
    expected_batch_key: str | None = None,
    expected_run_id: int | None = None,
) -> dict[str, Any]:
    """Generate (or reuse) the single snapshot for a business day."""
    now = now or dt.datetime.now(dt.UTC)
    batch = session.scalar(
        select(ChainBatch)
        .where(ChainBatch.trade_date == business_date, ChainBatch.source == "timer")
        .order_by(ChainBatch.scheduled_at.desc())
        .limit(1)
    )
    if batch is None:
        return {"ok": False, "reason": "no_batch"}
    cutoff = dt.datetime.combine(business_date, dt.time(15, 50), tzinfo=CST)
    body, items = _snapshot_body(session, business_date, batch, cutoff)
    if (expected_batch_key is not None and batch.batch_key != expected_batch_key) or (
        expected_run_id is not None and body["eod_run_ids"] != [expected_run_id]
    ):
        return {"ok": False, "reason": "upstream_eod_batch_mismatch"}
    digest = sha256_hex(canonical_json(body))
    snapshot_id = "snp_" + digest[:32]
    # The deterministic digest lets concurrent callers agree on ownership.
    # PostgreSQL waits for the winning transaction to persist all its items.
    inserted = session.scalar(
        pg_insert(ChainSnapshot)
        .values(
            snapshot_id=snapshot_id,
            business_date=business_date,
            cutoff_at=cutoff,
            protocol_version=PROTOCOL_VERSION,
            eligibility_policy_version=ELIGIBILITY_POLICY,
            universe_version=batch.universe_version,
            batch_keys=body["batch_keys"],
            body=body,
            digest=digest,
            generated_at=now,
            generator_version=ENGINE_VERSION,
        )
        .on_conflict_do_nothing()
        .returning(ChainSnapshot.snapshot_id)
    )
    if inserted is None:
        existing = session.scalars(
            select(ChainSnapshot.snapshot_id).where(
                ChainSnapshot.business_date == business_date,
                ChainSnapshot.protocol_version == PROTOCOL_VERSION,
                ChainSnapshot.cutoff_at == cutoff,
                ChainSnapshot.digest == digest,
            )
        ).one()
        return {
            "ok": True,
            "snapshot_id": existing,
            "digest": digest,
            "reused": True,
            "status": body["status"],
            "body": body,
        }
    for section, bucket, uid, code in items:
        session.execute(
            pg_insert(ChainSnapshotItem)
            .values(
                snapshot_id=snapshot_id,
                section=section,
                bucket=bucket,
                item_key=uid or code or bucket,
                decision_uid=uid,
                code=code,
                batch_key=batch.batch_key,
                detail={},
            )
            .on_conflict_do_nothing(index_elements=["snapshot_id", "section", "bucket", "item_key"])
        )
    session.flush()
    return {
        "ok": True,
        "snapshot_id": snapshot_id,
        "digest": digest,
        "reused": False,
        "status": body["status"],
        "body": body,
    }
