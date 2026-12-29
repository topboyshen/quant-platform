"""ETF record chain snapshot assembly and outcome collection counts (M10).

Reads existing append-only facts and stores only the deterministic snapshot
envelope plus its expandable items. Version 3 stores outcome counts in
``collection``. The older web client dereferences ``progress`` unconditionally,
so the hashed body also carries just the raw fields it reads during rollback.
No prior snapshot is rewritten or rescored.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from qp.models.chain import (
    ChainAttempt,
    ChainBatch,
    ChainDecision,
    ChainSnapshot,
    ChainSnapshotItem,
    ChainUniverseMember,
)
from qp.models.signals import EodRun
from qp.signals import chain_read
from qp.signals.chain_base import (
    CST,
    ELIGIBILITY_POLICY,
    HORIZONS,
    PROTOCOL_VERSION,
    canonical_json,
    lock_scheduled_day,
    natural_batch_key,
    scheduled_run,
    scheduled_run_filter,
    sha256_hex,
)

SNAPSHOT_GENERATOR = "qp-chain.snapshot.v3"

_LEGACY_COLLECTION_FIELDS = (
    "matured",
    "waiting",
    "expired_uncollected",
    "legacy_eligible",
    "last_new_eligible_date",
    "next_expected_maturity",
    "primary_horizon_sessions",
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


def latest_snapshot(
    session: Session, day: dt.date | None, *, generated_through: dt.datetime | None = None
) -> ChainSnapshot | None:
    stmt = select(ChainSnapshot)
    if generated_through is not None:
        stmt = stmt.where(ChainSnapshot.generated_at <= generated_through)
    if day is not None:
        stmt = stmt.where(ChainSnapshot.business_date == day)
    return session.scalar(
        stmt.order_by(
            ChainSnapshot.business_date.desc(), ChainSnapshot.generated_at.desc(), ChainSnapshot.snapshot_id.desc()
        ).limit(1)
    )


def _v1_run_ids(session: Session, snapshot: ChainSnapshot) -> list[int]:
    """Recover only a single provable attempt without mutating the v1 publication.

    v1 hashed the body without run IDs but saved a checked-item manifest and
    the original run reference on each native decision. A retry reuses its UID,
    so even identical counts cannot disambiguate two attempts at publication.
    """
    body = snapshot.body
    day = snapshot.business_date
    cutoff = dt.datetime.combine(day, dt.time(15, 50), tzinfo=CST)
    if (
        snapshot.generator_version != "qp-chain.v1"
        or snapshot.protocol_version != PROTOCOL_VERSION
        or body.get("protocol_version") != PROTOCOL_VERSION
        or body.get("eligibility_policy_version") != ELIGIBILITY_POLICY
        or snapshot.eligibility_policy_version != ELIGIBILITY_POLICY
        or body.get("business_date") != day.isoformat()
        or snapshot.cutoff_at != cutoff
        or body.get("cutoff_at") != cutoff.isoformat()
        or body.get("status") != "complete"
        or sha256_hex(canonical_json(body)) != snapshot.digest
        or snapshot.snapshot_id != "snp_" + snapshot.digest[:32]
    ):
        return []
    checked = session.scalars(
        select(ChainSnapshotItem).where(
            ChainSnapshotItem.snapshot_id == snapshot.snapshot_id,
            ChainSnapshotItem.section == "funnel",
            ChainSnapshotItem.bucket == "checked",
        )
    ).all()
    codes = set(
        session.scalars(
            select(ChainUniverseMember.code).where(ChainUniverseMember.universe_version == snapshot.universe_version)
        )
    )
    if (
        not codes
        or len(checked) != len(codes)
        or {item.code for item in checked} != codes
        or (body.get("funnel") or {}).get("checked") != len(codes)
        or any(
            not item.decision_uid or item.item_key != item.decision_uid or item.batch_key != snapshot.batch_keys[0]
            for item in checked
        )
    ):
        return []
    published = snapshot.generated_at
    attempts = session.execute(
        select(ChainDecision.decision_uid, ChainDecision.code, ChainDecision.input_evidence_ref, ChainAttempt.run_id)
        .join(ChainAttempt, ChainAttempt.decision_uid == ChainDecision.decision_uid)
        .where(
            ChainDecision.batch_key == snapshot.batch_keys[0],
            ChainDecision.universe_version == snapshot.universe_version,
            ChainDecision.trade_date == day,
            ChainDecision.origin == "native",
            ChainDecision.created_at <= published,
            ChainAttempt.created_at <= published,
        )
    ).all()
    ids = {row.run_id for row in attempts}
    if (
        len(ids) != 1
        or len(attempts) != len(checked)
        or {(row.decision_uid, row.code) for row in attempts} != {(item.decision_uid, item.code) for item in checked}
        or any(row.input_evidence_ref != f"run:{row.run_id}" for row in attempts)
    ):
        return []
    run_id = session.scalar(
        select(EodRun.run_id).where(
            EodRun.run_id.in_(ids),
            EodRun.decision_date == day,
            EodRun.finished_at <= published,
            scheduled_run_filter(cutoff=published + dt.timedelta(microseconds=1)),
        )
    )
    return [run_id] if run_id is not None else []


def snapshot_run_ids(session: Session, snapshot: ChainSnapshot) -> list[int]:
    """Explicit IDs for new publications, verified checked-item evidence for v1."""
    body = snapshot.body or {}
    keys = [natural_batch_key(snapshot.business_date)]
    if (
        body.get("batch_keys") != keys
        or snapshot.batch_keys != keys
        or body.get("universe_version") != snapshot.universe_version
    ):
        return []
    if "eod_run_ids" not in body:
        return _v1_run_ids(session, snapshot)
    ids = body["eod_run_ids"]
    if not isinstance(ids, list) or not all(type(run_id) is int and run_id > 0 for run_id in ids):
        return []
    return ids


def _scheduled_decisions(
    session: Session,
    cutoff: dt.datetime,
    *,
    visible_before: dt.datetime | None = None,
    run_ids: list[int] | None = None,
    live_outcomes: bool = False,
) -> list[dict[str, Any]]:
    day = cutoff.astimezone(CST).date()
    return chain_read.decision_rows(
        session,
        horizon=max(HORIZONS),
        start=day,
        end=day,
        as_of=day,
        cutoff_at=visible_before,
        natural_only=True,
        snapshot_cutoff=cutoff,
        run_ids=run_ids,
        live_outcomes=live_outcomes,
    )


def snapshot_decisions(
    session: Session, snapshot: ChainSnapshot, *, live_outcomes: bool = False
) -> list[dict[str, Any]]:
    """Read only the evidence that belongs to this published snapshot."""
    ids = snapshot_run_ids(session, snapshot)
    if not ids or snapshot.eligibility_policy_version != ELIGIBILITY_POLICY:
        return []
    return [
        row
        for row in _scheduled_decisions(
            session,
            snapshot.cutoff_at,
            visible_before=snapshot.generated_at + dt.timedelta(microseconds=1),
            run_ids=ids,
            live_outcomes=live_outcomes,
        )
        if row["batch_key"] in snapshot.batch_keys and row["universe_version"] == snapshot.universe_version
    ]


def collection_counts(
    session: Session, cutoff: dt.datetime, *, today: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    """Count today's admitted batch and earlier eligible decisions visible at cutoff."""
    day = cutoff.astimezone(CST).date()
    if today is None:
        today = _scheduled_decisions(session, cutoff)
    rows = [
        row
        for row in chain_read.decision_rows(
            session,
            horizon=max(HORIZONS),
            end=day - dt.timedelta(days=1),
            cutoff_at=cutoff,
            eligible_only=True,
            include_manual=False,
            exclude_import_mirrors=True,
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
    return {
        "scope": "cumulative",
        "matured": matured,
        "waiting": waiting,
        "expired_uncollected": expired,
        "invalid": invalid,
        "eligible_total": len(rows),
        "legacy_eligible": legacy,
        "primary_horizon_sessions": max(HORIZONS),
        "last_new_eligible_date": last_eligible.isoformat() if last_eligible else None,
        "next_expected_maturity": next_maturity.isoformat() if next_maturity else None,
    }


def _snapshot_body(
    session: Session,
    business_date: dt.date,
    batch: ChainBatch,
    cutoff: dt.datetime,
    *,
    visible_before: dt.datetime | None = None,
) -> tuple[dict[str, Any], list[tuple[str, str, str | None, str | None]]]:
    """Assemble the deterministic snapshot body plus its expandable items."""
    decisions = [
        row
        for row in _scheduled_decisions(session, cutoff, visible_before=visible_before)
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

    collection = collection_counts(session, min(cutoff, visible_before or cutoff), today=decisions)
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
        "collection": collection,
        "progress": {key: collection[key] for key in _LEGACY_COLLECTION_FIELDS},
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
    # Concurrent publishers can reuse the same digest. Scheduled writers
    # must wait until the snapshot and all of its items commit together.
    lock_scheduled_day(session, business_date, shared=True)
    if expected_run_id is not None:
        latest = scheduled_run(session, business_date)
        if latest is None or latest.run_id != expected_run_id or latest.status != "success":
            return {"ok": False, "reason": "upstream_eod_batch_mismatch"}
    now = now or dt.datetime.now(dt.UTC)
    visible_before = min(chain_read.day_end(business_date), now + dt.timedelta(microseconds=1))
    batch = session.scalar(
        select(ChainBatch)
        .where(
            ChainBatch.trade_date == business_date, ChainBatch.source == "timer", ChainBatch.created_at < visible_before
        )
        .order_by(ChainBatch.scheduled_at.desc())
        .limit(1)
    )
    if batch is None:
        return {"ok": False, "reason": "no_batch"}
    cutoff = dt.datetime.combine(business_date, dt.time(15, 50), tzinfo=CST)
    body, items = _snapshot_body(session, business_date, batch, cutoff, visible_before=visible_before)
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
            generator_version=SNAPSHOT_GENERATOR,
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
