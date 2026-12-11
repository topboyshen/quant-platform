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

from qp.signals.chain_base import CST, ELIGIBILITY_POLICY


def day_end(day: dt.date) -> dt.datetime:
    """Exclusive cutoff, independent of the database and host time zones."""
    return dt.datetime.combine(day + dt.timedelta(days=1), dt.time.min, tzinfo=CST)


def unverified_native_fill(row: Mapping[str, Any]) -> bool:
    """Imported data predates attempt binding. Native fills must match their attempt and horizon."""
    if row.get("origin") != "native" or row.get("execution_state") != "filled":
        return False
    expected = row.get("expected_maturity_date")
    return (
        "source_attempt_id" in row
        and (row["source_attempt_id"] is None or row["source_attempt_id"] != row.get("attempt_id"))
    ) or (expected is not None and row.get("exit_date") != expected)


def decision_rows(
    session: Session,
    *,
    horizon: int,
    start: dt.date | None = None,
    end: dt.date | None = None,
    as_of: dt.date | None = None,
    natural_only: bool = False,
    eligible_only: bool = False,
    cutoff_at: dt.datetime | None = None,
) -> list[dict[str, Any]]:
    """Return the current chain, or only evidence known by the requested day.

    Ranking of attempts mirrors chain_decision_canonical_attempt. A NULL
    outcome binding can retract a prior result (e.g. an expiry sweep), but
    cannot prove a live fill. The gate checks the binding after selection.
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
        "replay": as_of is not None,
        "natural": natural_only,
        "eligible_only": eligible_only,
    }
    sql = text("""
        SELECT d.decision_uid, d.trade_date, d.code, d.name, d.origin, d.attribution_status,
               d.universe_version, d.batch_key, b.source AS batch_source,
               b.expected_target_count, b.universe_version AS batch_universe,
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
               o.horizon_sessions, o.result_state, o.execution_state,
               o.entry_date, o.exit_date, o.created_at AS collected_at,
               o.net_return, o.excess_return, o.benchmark_return,
               o.expected_maturity_date, o.evaluation_as_of,
               COALESCE(um.sector, td.sector, 'unknown') AS sector,
               td.raw_signals, td.raw_trigger_count, td.decision_state, td.data_status, td.id AS decision_id,
               c.run_id, c.attempt_id, c.run_status, c.failed_count, c.legacy_run_id, c.target_count, c.evaluated_count
        FROM signals.chain_decision d
        JOIN signals.chain_batch b ON b.batch_key = d.batch_key AND b.trade_date = d.trade_date
        JOIN LATERAL (
            SELECT a.run_id, a.attempt_id, r.status AS run_status, r.failed_count, r.legacy_run_id,
                   r.target_count, r.evaluated_count, r.details->>'batch_source' AS declared_source
            FROM signals.chain_attempt a
            LEFT JOIN signals.eod_run r ON r.run_id = a.run_id AND r.decision_date = d.trade_date
            WHERE a.decision_uid = d.decision_uid AND a.created_at < :cutoff
              AND (NOT :replay OR (a.started_at < :cutoff AND a.completed_at < :cutoff
                                   AND r.started_at < :cutoff AND r.finished_at < :cutoff))
            ORDER BY CASE WHEN r.status = 'success' THEN 0 ELSE 1 END,
                     COALESCE(a.completed_at, a.started_at) DESC NULLS LAST, a.run_id DESC
            LIMIT 1
        ) c ON TRUE
        LEFT JOIN LATERAL (
            SELECT verdict, reason_code, reason_detail FROM signals.chain_eligibility
            WHERE decision_uid = d.decision_uid AND policy_version = :policy
              AND created_at < :cutoff AND evaluated_at < :cutoff
              AND (d.origin <> 'native' OR reason_detail->>'run_id' = c.run_id::text
                   OR (reason_detail->>'run_id' IS NULL AND verdict <> 'eligible'))
            ORDER BY evaluation_seq DESC LIMIT 1
        ) e ON TRUE
        LEFT JOIN LATERAL (
            SELECT state FROM signals.chain_state
            WHERE decision_uid = d.decision_uid AND source_attempt_id = c.attempt_id AND aspect = 'signal'
              AND created_at < :cutoff AND observed_at < :cutoff
            ORDER BY state_seq DESC LIMIT 1
        ) ss ON TRUE
        LEFT JOIN LATERAL (
            SELECT state FROM signals.chain_state
            WHERE decision_uid = d.decision_uid AND source_attempt_id = c.attempt_id AND aspect = 'risk'
              AND created_at < :cutoff AND observed_at < :cutoff
            ORDER BY state_seq DESC LIMIT 1
        ) sr ON TRUE
        LEFT JOIN LATERAL (
            SELECT * FROM signals.chain_outcome
            WHERE decision_uid = d.decision_uid AND horizon_sessions = :horizon
              AND (source_attempt_id IS NULL OR source_attempt_id = c.attempt_id)
              AND created_at < :cutoff
              AND (evaluation_as_of IS NULL OR evaluation_as_of <= :as_of)
              AND (entry_date IS NULL OR entry_date <= :as_of)
              AND (exit_date IS NULL OR exit_date <= :as_of)
            ORDER BY revision DESC LIMIT 1
        ) o ON TRUE
        LEFT JOIN signals.target_decision td
          ON td.run_id = c.run_id AND td.code = d.code AND td.decision_date = d.trade_date
        LEFT JOIN signals.chain_universe_member um
          ON um.universe_version = d.universe_version AND um.code = d.code
        WHERE d.trade_date BETWEEN :start AND :end
          AND d.created_at < :cutoff AND b.created_at < :cutoff
          AND (d.imported_at IS NULL OR d.imported_at < :cutoff)
          AND (NOT :eligible_only OR e.verdict = 'eligible')
          AND (NOT :natural OR (d.origin = 'native' AND b.source = 'timer'
                               AND d.attribution_status = 'confirmed' AND c.legacy_run_id IS NULL
                               AND COALESCE(c.declared_source, 'timer') = 'timer'))
        ORDER BY d.trade_date, td.id, d.decision_uid
    """)
    return [dict(row) for row in session.execute(sql, params).mappings()]
