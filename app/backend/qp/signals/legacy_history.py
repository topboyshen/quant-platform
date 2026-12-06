"""Read-only import and reconciliation of legacy swing history.

The legacy SQLite database is opened with ``mode=ro``; qp only writes to its own
``signals`` schema. The importer preserves every legacy attempt, the stored raw
signal payloads and the legacy trend-signal log. ``reconcile_legacy_history``
repairs rows created by the earlier one-run/raw-signal-less importer without
touching live qp runs.
"""

from __future__ import annotations

import datetime as dt
import json
import sqlite3
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from qp.models.signals import EodRun, TargetDecision, TrendSignal

CST = dt.timezone(dt.timedelta(hours=8))
LEGACY_SOURCE = "legacy_swing_macro"
TEMPORARY_ATTEMPT_BASE = 100_000


def _connect_ro(path: str | Path) -> sqlite3.Connection:
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    return con


def _dt(value: Any) -> dt.datetime | None:
    if not value:
        return None
    try:
        parsed = dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=CST)


def _date(value: Any) -> dt.date | None:
    if not value:
        return None
    try:
        return dt.date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _json(value: Any, default: Any) -> Any:
    if not value:
        return default
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


def _raw_signals(row: sqlite3.Row) -> list[Any]:
    """Return the legacy raw signal list, never a non-list JSON value."""
    if "raw_signals_json" not in row.keys():
        return []
    value = _json(row["raw_signals_json"], [])
    return value if isinstance(value, list) else []


def _run_details(run_row: sqlite3.Row, attempt_no: int) -> dict[str, Any]:
    return {
        "imported_from": LEGACY_SOURCE,
        "legacy_run_id": run_row["run_id"],
        "legacy_attempt_no": attempt_no,
    }


def _legacy_runs(con: sqlite3.Connection, date_text: str) -> list[sqlite3.Row]:
    return con.execute("SELECT * FROM swing_eod_run WHERE decision_date=? ORDER BY id", (date_text,)).fetchall()


def _legacy_decisions(con: sqlite3.Connection, run_id: str) -> list[sqlite3.Row]:
    return con.execute(
        "SELECT * FROM eod_target_decision WHERE run_id=? ORDER BY code, decision_id", (run_id,)
    ).fetchall()


def _insert_run(
    session: Session,
    run_row: sqlite3.Row,
    *,
    day: dt.date,
    attempt_no: int,
    decisions: list[sqlite3.Row],
) -> EodRun:
    run = EodRun(
        decision_date=day,
        attempt_no=attempt_no,
        data_date=_date(run_row["data_date"]),
        status=run_row["status"] or "success",
        decision_outcome=run_row["decision_outcome"],
        target_count=int(run_row["target_count"] or 0),
        evaluated_count=int(run_row["evaluated_count"] or 0),
        failed_count=int(run_row["failed_count"] or 0),
        signal_count=int(run_row["signal_count"] or 0),
        allowed_signal_count=int(run_row["allowed_signal_count"] or 0),
        blocked_signal_count=int(run_row["blocked_signal_count"] or 0),
        reason_codes=_json(run_row["reason_codes"], []),
        details=_run_details(run_row, attempt_no),
        legacy_run_id=run_row["run_id"],
        started_at=_dt(run_row["started_at"]) or dt.datetime.now(CST),
        finished_at=_dt(run_row["completed_at"]),
    )
    session.add(run)
    session.flush()
    for row in decisions:
        session.add(
            TargetDecision(
                run_id=run.run_id,
                decision_date=day,
                code=row["code"],
                name=row["name"] or "",
                sector=row["sector"] or "",
                data_status=row["data_status"],
                decision_state=row["decision_state"],
                risk_action=row["risk_action"],
                risk_level=row["risk_level"],
                reason_code=row["reason_code"] or "",
                reference_close=row["reference_close"],
                raw_trigger_count=int(row["raw_trigger_count"] or 0),
                raw_signals=_raw_signals(row),
            )
        )
    session.flush()
    return run


def _insert_trend_signals(
    session: Session, con: sqlite3.Connection, date_text: str, day: dt.date, *, dry_run: bool = False
) -> int:
    """Copy legacy trend-signal log rows that are not already present for the date."""
    seen = {
        (code, signal_type)
        for code, signal_type in session.execute(
            select(TrendSignal.code, TrendSignal.signal_type).where(TrendSignal.decision_date == day)
        )
    }
    added = 0
    for row in con.execute("SELECT * FROM trend_signal WHERE date=? ORDER BY id", (date_text,)).fetchall():
        key = (str(row["code"]), str(row["signal_type"]))
        if key in seen:
            continue
        added += 1
        seen.add(key)
        if dry_run:
            continue
        session.add(
            TrendSignal(
                decision_date=day,
                code=row["code"],
                name=row["name"] or "",
                signal_type=row["signal_type"],
                period=row["period"],
                data_date=_date(row["data_date"]),
                title=row["title"] or "",
                detail=_json(row["detail"], {}),
                confidence=row["confidence"] or 0,
                notified_at=_dt(row["notified_at"]),
            )
        )
    if not dry_run:
        session.flush()
    return added


def import_legacy_history(
    session: Session, db_path: str | Path, *, before: dt.date | None = None
) -> dict[str, list[str]]:
    """Import every legacy decision date older than ``before`` that qp does not have yet.

    All legacy attempts for a date are preserved as separate ``EodRun`` rows with
    chronological ``attempt_no`` values. Live qp dates are never touched.
    """
    con = _connect_ro(db_path)
    try:
        dates = [
            row[0] for row in con.execute("SELECT DISTINCT decision_date FROM swing_eod_run ORDER BY decision_date")
        ]
        existing = set(session.scalars(select(EodRun.decision_date).distinct()))
        imported: list[str] = []
        skipped: list[str] = []
        for date_text in dates:
            day = _date(date_text)
            if day is None:
                continue
            if (before is not None and day >= before) or day in existing:
                skipped.append(date_text)
                continue
            runs = _legacy_runs(con, date_text)
            if not runs:
                continue
            for attempt_no, run_row in enumerate(runs, start=1):
                _insert_run(
                    session,
                    run_row,
                    day=day,
                    attempt_no=attempt_no,
                    decisions=_legacy_decisions(con, run_row["run_id"]),
                )
            _insert_trend_signals(session, con, date_text, day)
            imported.append(date_text)
        return {"imported": imported, "skipped": skipped}
    finally:
        con.close()


def _reconcile_raw_signals(
    session: Session, qp_run: EodRun, decisions: list[sqlite3.Row], *, dry_run: bool = False
) -> int:
    by_code = {str(row["code"]): row for row in decisions}
    updated = 0
    for decision in session.scalars(select(TargetDecision).where(TargetDecision.run_id == qp_run.run_id)):
        row = by_code.get(str(decision.code))
        if row is None:
            continue
        raw = _raw_signals(row)
        if raw and decision.raw_signals != raw:
            updated += 1
            if not dry_run:
                decision.raw_signals = raw
    return updated


def reconcile_legacy_history(
    session: Session,
    db_path: str | Path,
    *,
    before: dt.date | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Repair already-imported legacy dates without touching live qp runs.

    Existing imported runs are renumbered to their legacy chronology, missing
    attempts are inserted, and ``target_decision.raw_signals`` is filled from
    the legacy ``raw_signals_json``. A date with any live (non-legacy) run is
    skipped entirely. ``dry_run`` reports the same counts without writing.
    """
    con = _connect_ro(db_path)
    try:
        dates = [
            row[0] for row in con.execute("SELECT DISTINCT decision_date FROM swing_eod_run ORDER BY decision_date")
        ]
        reconciled: list[str] = []
        skipped_live: list[str] = []
        skipped_unknown: list[str] = []
        raw_signals_updated = 0
        runs_added = 0
        runs_renumbered = 0
        trend_signals_added = 0
        for date_text in dates:
            day = _date(date_text)
            if day is None:
                continue
            if before is not None and day >= before:
                continue
            qp_runs = list(
                session.scalars(
                    select(EodRun).where(EodRun.decision_date == day).order_by(EodRun.attempt_no, EodRun.run_id)
                )
            )
            if not qp_runs:
                continue
            if any(run.legacy_run_id is None for run in qp_runs):
                skipped_live.append(date_text)
                continue
            legacy_runs = _legacy_runs(con, date_text)
            if not legacy_runs:
                skipped_unknown.append(date_text)
                continue
            legacy_ids = [str(row["run_id"]) for row in legacy_runs]
            if len(set(legacy_ids)) != len(legacy_ids):
                skipped_unknown.append(date_text)
                continue
            imported_by_id = {str(run.legacy_run_id): run for run in qp_runs if run.legacy_run_id is not None}
            if set(imported_by_id) - set(legacy_ids):
                skipped_unknown.append(date_text)
                continue

            for run_row in legacy_runs:
                qp_run = imported_by_id.get(str(run_row["run_id"]))
                if qp_run is None:
                    continue
                raw_signals_updated += _reconcile_raw_signals(
                    session, qp_run, _legacy_decisions(con, run_row["run_id"]), dry_run=dry_run
                )

            target_attempt = {run_id: index + 1 for index, run_id in enumerate(legacy_ids)}
            missing = [
                (target_attempt[run_id], run_row)
                for run_id, run_row in zip(legacy_ids, legacy_runs, strict=True)
                if run_id not in imported_by_id
            ]
            renumbered = [run for run in qp_runs if run.attempt_no != target_attempt[str(run.legacy_run_id)]]
            if missing or renumbered:
                runs_added += len(missing)
                runs_renumbered += len(renumbered)
                if not dry_run:
                    base = max([run.attempt_no for run in qp_runs] + [len(legacy_runs)]) + TEMPORARY_ATTEMPT_BASE
                    for index, run in enumerate(
                        sorted(qp_runs, key=lambda item: target_attempt[str(item.legacy_run_id)])
                    ):
                        run.attempt_no = base + index
                    session.flush()
                    for attempt_no, run_row in missing:
                        _insert_run(
                            session,
                            run_row,
                            day=day,
                            attempt_no=attempt_no,
                            decisions=_legacy_decisions(con, run_row["run_id"]),
                        )
                    session.flush()
                    for run in qp_runs:
                        run.attempt_no = target_attempt[str(run.legacy_run_id)]
                    session.flush()

            trend_signals_added += _insert_trend_signals(session, con, date_text, day, dry_run=dry_run)
            reconciled.append(date_text)
        return {
            "dry_run": dry_run,
            "reconciled": reconciled,
            "skipped_live": skipped_live,
            "skipped_unknown": skipped_unknown,
            "raw_signals_updated": raw_signals_updated,
            "runs_added": runs_added,
            "runs_renumbered": runs_renumbered,
            "trend_signals_added": trend_signals_added,
        }
    finally:
        con.close()
