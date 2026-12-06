"""Legacy swing history import: read-only, idempotent, never touches today's run."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import sqlite3
from pathlib import Path

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from qp.models.signals import EodRun, TargetDecision, TrendSignal
from qp.signals.legacy_history import import_legacy_history, reconcile_legacy_history

D1, D2, TODAY = "2026-11-11", "2026-11-12", "2026-11-13"


def _create_schema(con: sqlite3.Connection) -> None:
    con.executescript("""
    CREATE TABLE swing_eod_run (id INTEGER PRIMARY KEY, run_id TEXT, decision_date TEXT,
      data_date TEXT, status TEXT, started_at TEXT, completed_at TEXT, target_count INT,
      evaluated_count INT, failed_count INT, signal_count INT, allowed_signal_count INT,
      blocked_signal_count INT, decision_outcome TEXT, reason_codes TEXT, details TEXT,
      created_at TEXT);
    CREATE TABLE eod_target_decision (decision_id TEXT PRIMARY KEY, run_id TEXT, snapshot_id TEXT,
      decision_date TEXT, decision_at TEXT, data_date TEXT, code TEXT, name TEXT, sector TEXT,
      data_status TEXT, decision_state TEXT, raw_trigger_count INT, raw_signals_json TEXT,
      risk_action TEXT, risk_level TEXT, reason_code TEXT, reference_close REAL,
      validation_split TEXT, created_at TEXT);
    CREATE TABLE trend_signal (id INTEGER PRIMARY KEY, date TEXT, code TEXT, name TEXT,
      signal_type TEXT, period TEXT, data_date TEXT, title TEXT, detail TEXT, confidence REAL,
      notified_at TEXT, created_at TEXT);
    """)


def make_db(tmp_path: Path) -> Path:
    path = tmp_path / "swing_macro.db"
    con = sqlite3.connect(path)
    _create_schema(con)
    for i, day in enumerate((D1, D2, TODAY), start=1):
        con.execute(
            "INSERT INTO swing_eod_run VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                i,
                f"run-{day}",
                day,
                day,
                "success",
                f"{day}T15:30:00+08:00",
                f"{day}T15:31:00+08:00",
                40,
                40,
                0,
                1,
                1,
                0,
                "emitted",
                "[]",
                "{}",
                f"{day}T15:31:00+08:00",
            ),
        )
        con.execute(
            "INSERT INTO eod_target_decision VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                f"dec-{day}",
                f"run-{day}",
                "snap",
                day,
                f"{day}T15:30:30+08:00",
                day,
                "510300",
                "沪深300ETF",
                "宽基",
                "ok",
                "allowed",
                1,
                json.dumps(
                    [
                        {
                            "signal_type": "volume_breakout_ma60",
                            "period": "D",
                            "title": "放量突破",
                            "confidence": 0.55,
                            "detail": {"data_date": day, "close": 4.12},
                        }
                    ],
                    ensure_ascii=False,
                ),
                "allowed",
                "growth_ok",
                "trigger",
                4.12,
                "",
                f"{day}T15:30:30+08:00",
            ),
        )
        con.execute(
            "INSERT INTO trend_signal VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                i,
                day,
                "510300",
                "沪深300ETF",
                "volume_breakout_ma60",
                "D",
                day,
                "放量突破",
                '{"close": 4.12}',
                0.55,
                f"{day}T15:30:30+08:00",
                f"{day}T15:30:30+08:00",
            ),
        )
    con.commit()
    con.close()
    return path


def _insert_legacy_run(
    con: sqlite3.Connection,
    run_id: str,
    day: str,
    *,
    status: str,
    outcome: str,
    target_count: int,
    evaluated: int,
    failed: int,
    signals: int,
    allowed: int,
    blocked: int,
) -> None:
    con.execute(
        "INSERT INTO swing_eod_run (run_id, decision_date, data_date, status, started_at, completed_at, "
        "target_count, evaluated_count, failed_count, signal_count, allowed_signal_count, "
        "blocked_signal_count, decision_outcome, reason_codes, details, created_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            run_id,
            day,
            day,
            status,
            f"{day}T15:30:00+08:00",
            f"{day}T15:31:00+08:00",
            target_count,
            evaluated,
            failed,
            signals,
            allowed,
            blocked,
            outcome,
            "[]",
            "{}",
            f"{day}T15:31:00+08:00",
        ),
    )


def _insert_legacy_decision(
    con: sqlite3.Connection,
    decision_id: str,
    run_id: str,
    day: str,
    code: str,
    *,
    data_status: str,
    state: str,
    raw_signals: list[dict],
    trigger: int,
) -> None:
    con.execute(
        "INSERT INTO eod_target_decision (decision_id, run_id, snapshot_id, decision_date, decision_at, "
        "data_date, code, name, sector, data_status, decision_state, raw_trigger_count, "
        "raw_signals_json, risk_action, risk_level, reason_code, reference_close, validation_split, "
        "created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            decision_id,
            run_id,
            "snap",
            day,
            f"{day}T15:30:30+08:00",
            day,
            code,
            code,
            "宽基",
            data_status,
            state,
            trigger,
            json.dumps(raw_signals, ensure_ascii=False),
            "allowed" if state == "allowed" else "not_applicable",
            "growth_ok",
            "trigger" if trigger else "no_trigger",
            4.12,
            "",
            f"{day}T15:30:30+08:00",
        ),
    )


def make_multi_db(tmp_path: Path) -> Path:
    """D1 has a failed attempt followed by a successful one; D2 has one live-like run."""
    path = tmp_path / "swing_macro_multi.db"
    con = sqlite3.connect(path)
    _create_schema(con)
    _insert_legacy_run(
        con,
        "run-fail",
        D1,
        status="failed",
        outcome="data_unavailable",
        target_count=2,
        evaluated=0,
        failed=2,
        signals=0,
        allowed=0,
        blocked=0,
    )
    for code in ("510300", "510500"):
        _insert_legacy_decision(
            con,
            f"dec-fail-{code}",
            "run-fail",
            D1,
            code,
            data_status="failed",
            state="data_failed",
            raw_signals=[],
            trigger=0,
        )
    _insert_legacy_run(
        con,
        "run-ok",
        D1,
        status="success",
        outcome="emitted",
        target_count=2,
        evaluated=2,
        failed=0,
        signals=1,
        allowed=1,
        blocked=0,
    )
    _insert_legacy_decision(
        con,
        "dec-ok-510300",
        "run-ok",
        D1,
        "510300",
        data_status="ok",
        state="allowed",
        trigger=1,
        raw_signals=[
            {
                "signal_type": "weekly_macd_golden_cross",
                "period": "W",
                "title": "沪深300ETF 周线 MACD 金叉",
                "confidence": 0.6,
                "detail": {"data_date": D1, "dif": -0.01, "dea": -0.02},
            }
        ],
    )
    _insert_legacy_decision(
        con,
        "dec-ok-510500",
        "run-ok",
        D1,
        "510500",
        data_status="ok",
        state="no_trigger",
        raw_signals=[],
        trigger=0,
    )
    con.execute(
        "INSERT INTO trend_signal (date, code, name, signal_type, period, data_date, title, detail, "
        "confidence, notified_at, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (
            D1,
            "510300",
            "沪深300ETF",
            "weekly_macd_golden_cross",
            "W",
            D1,
            "沪深300ETF 周线 MACD 金叉",
            json.dumps({"dif": -0.01, "dea": -0.02}, ensure_ascii=False),
            0.6,
            f"{D1}T15:30:30+08:00",
            f"{D1}T15:30:30+08:00",
        ),
    )
    _insert_legacy_run(
        con,
        "run-D2",
        D2,
        status="success",
        outcome="no_signal",
        target_count=1,
        evaluated=1,
        failed=0,
        signals=0,
        allowed=0,
        blocked=0,
    )
    _insert_legacy_decision(
        con,
        "dec-D2",
        "run-D2",
        D2,
        "510300",
        data_status="ok",
        state="no_trigger",
        raw_signals=[],
        trigger=0,
    )
    con.commit()
    con.close()
    return path


def cleanup(engine) -> None:
    with Session(engine) as session:
        session.execute(delete(TrendSignal))
        session.execute(delete(TargetDecision))
        session.execute(delete(EodRun))
        session.commit()


def test_import_backfills_past_dates_and_skips_today(engine, tmp_path: Path):
    cleanup(engine)
    try:
        db = make_db(tmp_path)
        before_hash = hashlib.sha256(db.read_bytes()).hexdigest()
        with Session(engine) as session:
            result = import_legacy_history(session, db, before=dt.date(2026, 11, 13))
            session.commit()
            assert result["imported"] == [D1, D2]
            assert result["skipped"] == [TODAY]
            assert session.scalar(select(func.count()).select_from(EodRun)) == 2
            assert session.scalar(select(func.count()).select_from(TargetDecision)) == 2
            assert session.scalar(select(func.count()).select_from(TrendSignal)) == 2
            run = session.scalar(select(EodRun).where(EodRun.decision_date == dt.date(2026, 11, 11)))
            assert run.legacy_run_id == f"run-{D1}" and run.signal_count == 1
            decision = session.scalar(
                select(TargetDecision).where(TargetDecision.decision_date == dt.date(2026, 11, 11))
            )
            assert decision.raw_signals[0]["signal_type"] == "volume_breakout_ma60"
            signal = session.scalar(select(TrendSignal).where(TrendSignal.decision_date == dt.date(2026, 11, 11)))
            assert signal.detail == {"close": 4.12}

            again = import_legacy_history(session, db, before=dt.date(2026, 11, 13))
            session.commit()
            assert again["imported"] == []
            assert session.scalar(select(func.count()).select_from(EodRun)) == 2
        assert hashlib.sha256(db.read_bytes()).hexdigest() == before_hash
    finally:
        cleanup(engine)


def test_import_preserves_attempts_and_raw_signals(engine, tmp_path: Path):
    cleanup(engine)
    try:
        db = make_multi_db(tmp_path)
        with Session(engine) as session:
            result = import_legacy_history(session, db, before=dt.date(2026, 11, 13))
            session.commit()
            assert result["imported"] == [D1, D2]
            runs = session.scalars(
                select(EodRun).where(EodRun.decision_date == dt.date(2026, 11, 11)).order_by(EodRun.attempt_no)
            ).all()
            assert [run.attempt_no for run in runs] == [1, 2]
            assert [run.legacy_run_id for run in runs] == ["run-fail", "run-ok"]
            assert [run.status for run in runs] == ["failed", "success"]
            failed = session.scalars(select(TargetDecision).where(TargetDecision.run_id == runs[0].run_id)).all()
            assert len(failed) == 2
            assert {decision.decision_state for decision in failed} == {"data_failed"}
            allowed = session.scalar(
                select(TargetDecision).where(
                    TargetDecision.run_id == runs[1].run_id, TargetDecision.decision_state == "allowed"
                )
            )
            assert allowed.raw_signals[0]["signal_type"] == "weekly_macd_golden_cross"
            assert session.scalar(select(func.count()).select_from(TrendSignal)) == 1
    finally:
        cleanup(engine)


def test_reconcile_backfills_old_import_without_duplicates(engine, tmp_path: Path):
    cleanup(engine)
    cst = dt.timezone(dt.timedelta(hours=8))
    try:
        db = make_multi_db(tmp_path)
        with Session(engine) as session:
            # Simulate the old importer: only the last run, raw signals dropped.
            run = EodRun(
                decision_date=dt.date(2026, 11, 11),
                attempt_no=1,
                data_date=dt.date(2026, 11, 11),
                status="success",
                decision_outcome="emitted",
                target_count=2,
                evaluated_count=2,
                failed_count=0,
                signal_count=1,
                allowed_signal_count=1,
                blocked_signal_count=0,
                reason_codes=[],
                details={"imported_from": "legacy_swing_macro", "legacy_run_id": "run-ok"},
                legacy_run_id="run-ok",
                started_at=dt.datetime(2026, 11, 11, 15, 31, tzinfo=cst),
                finished_at=dt.datetime(2026, 11, 11, 15, 32, tzinfo=cst),
            )
            session.add(run)
            session.flush()
            session.add(
                TargetDecision(
                    run_id=run.run_id,
                    decision_date=dt.date(2026, 11, 11),
                    code="510300",
                    name="沪深300ETF",
                    sector="宽基",
                    data_status="ok",
                    decision_state="allowed",
                    risk_action="allowed",
                    risk_level="growth_ok",
                    reason_code="trigger",
                    reference_close=4.12,
                    raw_trigger_count=1,
                    raw_signals=[],
                    validation_split="live_oos",
                )
            )
            session.commit()

            preview = reconcile_legacy_history(session, db, before=dt.date(2026, 11, 13), dry_run=True)
            assert preview["dry_run"] is True
            assert preview["runs_added"] == 1
            assert preview["runs_renumbered"] == 1
            assert preview["raw_signals_updated"] == 1
            assert preview["trend_signals_added"] == 1
            assert session.scalar(select(func.count()).select_from(EodRun)) == 1

            repaired = reconcile_legacy_history(session, db, before=dt.date(2026, 11, 13))
            session.commit()
            assert repaired["runs_added"] == 1
            assert repaired["runs_renumbered"] == 1
            assert repaired["raw_signals_updated"] == 1
            assert repaired["trend_signals_added"] == 1
            runs = session.scalars(
                select(EodRun).where(EodRun.decision_date == dt.date(2026, 11, 11)).order_by(EodRun.attempt_no)
            ).all()
            assert [run.attempt_no for run in runs] == [1, 2]
            assert [run.legacy_run_id for run in runs] == ["run-fail", "run-ok"]
            allowed = session.scalar(
                select(TargetDecision).where(TargetDecision.run_id == runs[1].run_id, TargetDecision.code == "510300")
            )
            assert allowed.raw_signals[0]["signal_type"] == "weekly_macd_golden_cross"

            again = reconcile_legacy_history(session, db, before=dt.date(2026, 11, 13))
            session.commit()
            assert again["runs_added"] == 0
            assert again["runs_renumbered"] == 0
            assert again["raw_signals_updated"] == 0
            assert again["trend_signals_added"] == 0
            assert session.scalar(select(func.count()).select_from(EodRun)) == 2
    finally:
        cleanup(engine)


def test_reconcile_skips_dates_with_live_runs(engine, tmp_path: Path):
    cleanup(engine)
    cst = dt.timezone(dt.timedelta(hours=8))
    try:
        db = make_multi_db(tmp_path)
        with Session(engine) as session:
            live = EodRun(
                decision_date=dt.date(2026, 11, 12),
                attempt_no=1,
                data_date=dt.date(2026, 11, 12),
                status="success",
                decision_outcome="no_signal",
                target_count=1,
                evaluated_count=1,
                failed_count=0,
                signal_count=0,
                allowed_signal_count=0,
                blocked_signal_count=0,
                reason_codes=[],
                details={},
                legacy_run_id=None,
                started_at=dt.datetime(2026, 11, 12, 15, 31, tzinfo=cst),
                finished_at=dt.datetime(2026, 11, 12, 15, 32, tzinfo=cst),
            )
            session.add(live)
            session.flush()
            session.add(
                TargetDecision(
                    run_id=live.run_id,
                    decision_date=dt.date(2026, 11, 12),
                    code="510300",
                    name="沪深300ETF",
                    sector="宽基",
                    data_status="ok",
                    decision_state="no_trigger",
                    risk_action="not_applicable",
                    risk_level="ok",
                    reason_code="signal_not_triggered",
                    reference_close=4.12,
                    raw_trigger_count=0,
                    raw_signals=[],
                    validation_split="live_oos",
                )
            )
            session.commit()

            result = reconcile_legacy_history(session, db, before=dt.date(2026, 11, 13))
            session.commit()
            assert D2 in result["skipped_live"]
            assert session.scalar(select(func.count()).select_from(EodRun)) == 1
            assert session.scalar(select(func.count()).select_from(TargetDecision)) == 1
    finally:
        cleanup(engine)
