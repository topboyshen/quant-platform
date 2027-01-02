"""One decision per canonical attempt, optionally replayed at Shanghai day end.

The database's current_* views rank all revisions. Historical readers must
filter by visibility *before* ranking. A visible invalidation wins over an
older fill. Attribution also covers imported and non-trading samples, so
admission to the formal gate is a separate, stricter step.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Mapping
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from qp.signals.chain_base import CST, ELIGIBILITY_POLICY, session_window_ref
from qp.signals.entry_basis import entry_conflict


def day_end(day: dt.date) -> dt.datetime:
    """Exclusive cutoff, independent of the database and host time zones."""
    return dt.datetime.combine(day + dt.timedelta(days=1), dt.time.min, tzinfo=CST)


def _verified_window(row: Mapping[str, Any], horizon: int) -> bool:
    # Never re-read today's mutable calendar to rank a historical observation.
    # Old native revisions have no calendar reference, but their own attempt
    # may already have frozen both endpoints in the T+1 and T+N pending rows.
    entry, exit_day = row["entry_date"], row["exit_date"]
    if not entry or not exit_day or not row["trade_date"] < entry <= exit_day:
        return False
    if row["calendar_ref"] is not None:
        return row["calendar_ref"] == session_window_ref(horizon, entry, exit_day)
    return row["scheduled_entry"] == entry and row["scheduled_exit"] == exit_day


def display_risk_action(row: Mapping[str, Any]) -> str | None:
    """Interpret the binary audit flag only for a confirmed chain trigger."""
    if row.get("signal_state_source") != "chain" or row.get("risk_state_source") != "chain":
        return None
    if row.get("data_state") is None or row.get("signal_state") is None or row.get("risk_state") is None:
        return None
    if row["data_state"] != "complete" or row["signal_state"] == "not_triggered":
        return "not_applicable"
    if row["signal_state"] != "triggered" or row["risk_state"] not in ("allowed", "blocked"):
        return None
    return str(row["risk_state"])


def unverified_native_fill(row: Mapping[str, Any]) -> bool:
    """Imported data predates attempt binding. Native fills must match their attempt and horizon."""
    if row.get("execution_state") != "filled":
        return False
    if row.get("entry_conflict"):
        return True
    if row.get("origin") != "native":
        return False
    expected = row.get("expected_maturity_date")
    return (
        (
            "source_attempt_id" in row
            and (row["source_attempt_id"] is None or row["source_attempt_id"] != row.get("attempt_id"))
        )
        or (expected is not None and row.get("exit_date") != expected)
        or row.get("session_window_verified") is False
    )


def decision_rows(
    session: Session,
    *,
    horizon: int,
    start: dt.date | None = None,
    end: dt.date | None = None,
    as_of: dt.date | None = None,
    natural_only: bool = False,
    eligible_only: bool = False,
    include_manual: bool = True,
    exclude_import_mirrors: bool = False,
    cutoff_at: dt.datetime | None = None,
    snapshot_cutoff: dt.datetime | None = None,
    run_ids: list[int] | None = None,
    live_outcomes: bool = False,
    evaluation_clock: bool = False,
) -> list[dict[str, Any]]:
    """Return the current chain, or only evidence known by the requested day.

    Ranking of attempts mirrors chain_decision_canonical_attempt. A NULL
    outcome binding can retract a prior result (e.g. an expiry sweep), but
    cannot prove a live fill. The gate checks the binding after selection.
    A decision-day snapshot admits late scheduled attempts but freezes their
    evidence at registration or the intraday cutoff, whichever came later.
    The decision listing can request current outcomes for the selected attempts.
    Filter non-timer job evidence before ranking, so a mislabeled historical
    manual retry cannot displace the actual timer. Statistical callers exclude
    imported mirrors even if the native attempt was later invalidated.
    """
    cutoff = day_end(as_of) if as_of else dt.datetime.max.replace(tzinfo=dt.UTC)
    if cutoff_at is not None:
        cutoff = min(cutoff, cutoff_at)
        as_of = (cutoff.astimezone(CST) - dt.timedelta(microseconds=1)).date()
    params = {
        "policy": ELIGIBILITY_POLICY,
        "horizon": horizon,
        "start": start or dt.date.min,
        "end": min(end or dt.date.max, as_of or dt.date.max),
        "as_of": as_of or dt.date.max,
        "cutoff": cutoff,
        "snapshot": snapshot_cutoff is not None,
        "snapshot_cutoff": snapshot_cutoff or cutoff,
        "live_outcomes": live_outcomes,
        "evaluation_clock": evaluation_clock,
        "restrict_runs": run_ids is not None,
        "run_ids": run_ids or [],
        "replay": as_of is not None,
        "natural": natural_only,
        "allow_manual": include_manual and not natural_only,
        "exclude_mirrors": exclude_import_mirrors,
        "eligible_only": eligible_only,
    }
    sql = text("""
        WITH non_timer_jobs AS (
            SELECT DISTINCT j.result->>'run_id' AS run_id
            FROM ops.job_run j
            WHERE j.job_name IN ('signals.eod', 'signals.eod_retry') AND j.trigger <> 'timer'
              AND (NOT :replay OR (j.started_at < :cutoff AND j.finished_at < :cutoff))
        )
        SELECT d.decision_uid, d.trade_date, d.code, d.name, d.origin, d.attribution_status,
               d.universe_version, d.batch_key, b.source AS batch_source,
               b.expected_target_count, b.universe_version AS batch_universe,
               sd.state AS data_state, ss.basis AS signal_basis, sr.basis AS risk_basis, sr.reason_code AS risk_reason,
               e.verdict, e.reason_code, e.reason_detail->>'run_id' AS eligibility_run_id,
               COALESCE(ss.state, CASE WHEN td.raw_trigger_count > 0 THEN 'triggered'
                                       WHEN td.raw_trigger_count = 0 THEN 'not_triggered' END) AS signal_state,
               COALESCE(sr.state, CASE WHEN td.decision_state = 'blocked' OR td.risk_action = 'blocked' THEN 'blocked'
                                       WHEN td.risk_action = 'not_applicable' THEN 'not_applicable'
                                       WHEN td.decision_state IS NOT NULL THEN 'allowed' END) AS risk_state,
               CASE WHEN ss.state IS NOT NULL THEN 'chain'
                    WHEN td.raw_trigger_count IS NOT NULL THEN 'legacy_target_decision'
                    ELSE 'unknown' END AS signal_state_source,
               CASE WHEN sr.state IS NOT NULL THEN 'chain'
                    WHEN td.decision_state IS NOT NULL THEN 'legacy_target_decision'
                    ELSE 'unknown' END AS risk_state_source,
               o.outcome_uid, o.source_attempt_id, o.source_kind, o.revision,
               o.horizon_sessions, o.result_state, o.execution_state, o.entry_evidence,
               o.source_ref AS calendar_ref, cal.scheduled_entry, cal.scheduled_exit,
               o.entry_date, o.exit_date, o.created_at AS collected_at,
               o.net_return, o.excess_return, o.benchmark_return,
               o.expected_maturity_date, o.evaluation_as_of, o.last_evaluation, o.first_pending,
               COALESCE(um.sector, td.sector, 'unknown') AS sector,
               td.raw_signals, td.raw_trigger_count, td.validation_split, td.decision_state, td.data_status, td.id AS decision_id,
               c.run_id, c.attempt_id, c.run_status, c.failed_count, c.legacy_run_id, c.target_count, c.evaluated_count
        FROM signals.chain_decision d
        JOIN signals.chain_batch b ON b.batch_key = d.batch_key AND b.trade_date = d.trade_date
        JOIN LATERAL (
            SELECT a.run_id, a.attempt_id, a.source_decision_id, r.status AS run_status, r.failed_count, r.legacy_run_id,
                   (d.origin = 'migrated_v1' AND d.input_evidence_ref =
                        'target_decision:' || a.source_decision_id::text) AS owns_imported_state,
                   CASE WHEN :snapshot THEN least(:cutoff, greatest(:snapshot_cutoff, a.created_at + interval '1 microsecond'))
                        ELSE :cutoff END AS evidence_cutoff,
                   r.target_count, r.evaluated_count, r.details->>'batch_source' AS declared_source
            FROM signals.chain_attempt a
            LEFT JOIN signals.eod_run r ON r.run_id = a.run_id AND r.decision_date = d.trade_date
            WHERE a.decision_uid = d.decision_uid AND a.created_at < :cutoff
              AND (:allow_manual OR (COALESCE(r.details->>'batch_source', 'timer') = 'timer'
                   AND NOT EXISTS (SELECT 1 FROM non_timer_jobs j WHERE j.run_id = a.run_id::text)))
              AND (NOT :restrict_runs OR a.run_id = ANY(CAST(:run_ids AS bigint[])))
              AND (NOT :replay OR (a.started_at < :cutoff AND a.completed_at < :cutoff
                                   AND r.started_at < :cutoff AND r.finished_at < :cutoff))
            ORDER BY CASE WHEN r.status = 'success' THEN 0 ELSE 1 END,
                     COALESCE(a.completed_at, a.started_at) DESC NULLS LAST, a.run_id DESC
            LIMIT 1
        ) c ON TRUE
        LEFT JOIN LATERAL (
            SELECT verdict, reason_code, reason_detail FROM signals.chain_eligibility
            WHERE decision_uid = d.decision_uid AND policy_version = :policy
              AND created_at < c.evidence_cutoff AND evaluated_at < c.evidence_cutoff
              AND (d.origin <> 'migrated_v1' OR reason_detail->>'source_decision_id' IS NULL
                   OR reason_detail->>'source_decision_id' = c.source_decision_id::text)
              AND (d.origin <> 'native' OR reason_detail->>'run_id' = c.run_id::text
                   OR (reason_detail->>'run_id' IS NULL AND verdict <> 'eligible'))
            ORDER BY evaluation_seq DESC LIMIT 1
        ) e ON TRUE
        LEFT JOIN LATERAL (
            SELECT state FROM signals.chain_state
            WHERE decision_uid = d.decision_uid AND (source_attempt_id = c.attempt_id
                   OR (source_attempt_id IS NULL AND c.owns_imported_state))
              AND aspect = 'data'
              AND created_at < c.evidence_cutoff AND observed_at < c.evidence_cutoff
            ORDER BY state_seq DESC LIMIT 1
        ) sd ON TRUE
        LEFT JOIN LATERAL (
            SELECT state, basis FROM signals.chain_state
            WHERE decision_uid = d.decision_uid AND (source_attempt_id = c.attempt_id
                   OR (source_attempt_id IS NULL AND c.owns_imported_state))
              AND aspect = 'signal'
              AND created_at < c.evidence_cutoff AND observed_at < c.evidence_cutoff
            ORDER BY state_seq DESC LIMIT 1
        ) ss ON TRUE
        LEFT JOIN LATERAL (
            SELECT state, basis, reason_code FROM signals.chain_state
            WHERE decision_uid = d.decision_uid AND (source_attempt_id = c.attempt_id
                   OR (source_attempt_id IS NULL AND c.owns_imported_state))
              AND aspect = 'risk'
              AND created_at < c.evidence_cutoff AND observed_at < c.evidence_cutoff
            ORDER BY state_seq DESC LIMIT 1
        ) sr ON TRUE
        LEFT JOIN LATERAL (
            -- Apply the same cutoff and attempt binding to all horizons
            -- before checking whether this purchase has a single entry.
            WITH visible AS (
            SELECT DISTINCT ON (horizon_sessions) * FROM signals.chain_outcome
            WHERE decision_uid = d.decision_uid
              AND (source_attempt_id IS NULL OR source_attempt_id = c.attempt_id)
              -- Several imported attempts can share a UID. The v1 writer
              -- stored the actual original outcome ID on the unbound fill.
              AND (d.origin <> 'migrated_v1' OR source_attempt_id IS NOT NULL
                   OR (source_ref IS NULL AND c.source_decision_id IS NULL)
                   OR EXISTS (
                       SELECT 1 FROM signals.decision_outcome original
                       WHERE original.decision_id = c.source_decision_id
                         AND original.horizon_sessions = chain_outcome.horizon_sessions
                         AND source_ref = 'decision_outcome:' || original.id::text
                   ))
              AND (:live_outcomes OR (
                    created_at < c.evidence_cutoff
                    AND (evaluation_as_of IS NULL OR evaluation_as_of <= :as_of)
                    AND (entry_date IS NULL OR entry_date <= :as_of)
                    AND (exit_date IS NULL OR exit_date <= :as_of)
              ))
            ORDER BY horizon_sessions, revision DESC
            )
            -- Read the collection clock from the same visible revisions, not
            -- from a second query that could see later corrections. An expiry
            -- sweep and the registration of a pending slot are not evaluations.
            SELECT v.*, clocks.last_evaluation, clocks.first_pending, (
                SELECT jsonb_agg(jsonb_build_object(
                    'entry_date', entry_date, 'entry_price', entry_fill::text,
                    'execution_state', execution_state, 'fill_reason', coalesce(fill_reason, invalid_reason)
                ))
                FROM visible WHERE execution_state IN ('filled', 'unfilled')
            ) AS entry_evidence
            FROM (
                SELECT max(evaluation_as_of) FILTER (WHERE result_state IN ('matured','invalid')) AS last_evaluation,
                       min(expected_maturity_date) FILTER (
                           WHERE result_state IN ('pending_maturity','expired_uncollected')
                       ) AS first_pending
                FROM visible
                WHERE :evaluation_clock AND source_kind = 'native' AND source_attempt_id = c.attempt_id
                  AND d.origin = 'native' AND b.source = 'timer' AND d.attribution_status = 'confirmed'
                  AND c.run_status = 'success' AND c.failed_count = 0 AND c.legacy_run_id IS NULL
                  AND COALESCE(c.declared_source, 'timer') = 'timer'
                  AND NOT EXISTS (SELECT 1 FROM non_timer_jobs j WHERE j.run_id = c.run_id::text)
            ) clocks
            LEFT JOIN visible v ON v.horizon_sessions = :horizon
            WHERE :evaluation_clock OR v.horizon_sessions IS NOT NULL
        ) o ON TRUE
        LEFT JOIN LATERAL (
            SELECT max(expected_maturity_date) FILTER (WHERE horizon_sessions = 1) AS scheduled_entry,
                   max(expected_maturity_date) FILTER (WHERE horizon_sessions = :horizon) AS scheduled_exit
            FROM signals.chain_outcome
            WHERE decision_uid = d.decision_uid AND source_attempt_id = c.attempt_id
              AND result_state = 'pending_maturity' AND source_kind = 'native'
              AND horizon_sessions IN (1, :horizon) AND created_at <= o.created_at
              AND o.source_ref IS NULL AND o.execution_state = 'filled'
        ) cal ON TRUE
        LEFT JOIN signals.target_decision td
          ON td.run_id = c.run_id AND td.code = d.code AND td.decision_date = d.trade_date
        LEFT JOIN signals.chain_universe_member um
          ON um.universe_version = d.universe_version AND um.code = d.code
        WHERE d.trade_date BETWEEN :start AND :end
          AND d.created_at < :cutoff AND b.created_at < :cutoff
          AND (d.imported_at IS NULL OR d.imported_at < :cutoff)
          AND (NOT :eligible_only OR e.verdict = 'eligible')
          AND (NOT :exclude_mirrors OR d.origin <> 'migrated_v1' OR NOT EXISTS (
              SELECT 1
              FROM signals.chain_attempt na
              JOIN signals.chain_decision nd ON nd.decision_uid = na.decision_uid
              WHERE na.run_id = c.run_id AND nd.trade_date = d.trade_date AND nd.code = d.code
                AND nd.origin = 'native' AND na.created_at < :cutoff AND nd.created_at < :cutoff
          ))
          AND (NOT :natural OR (d.origin = 'native' AND b.source = 'timer'
                               AND d.attribution_status = 'confirmed' AND c.legacy_run_id IS NULL
                               AND COALESCE(c.declared_source, 'timer') = 'timer'))
        ORDER BY d.trade_date, td.id, d.decision_uid
    """)
    rows = [dict(row) for row in session.execute(sql, params).mappings()]
    for row in rows:
        if not evaluation_clock:
            row.pop("last_evaluation")
            row.pop("first_pending")
        row["entry_conflict"] = entry_conflict(row.pop("entry_evidence") or [])
        if row["origin"] == "native" and row["execution_state"] == "filled":
            row["session_window_verified"] = _verified_window(row, horizon)
    return rows
