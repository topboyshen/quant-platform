"""Continuous dual-engine job, timer and CLI tests."""

from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlalchemy import delete
from sqlalchemy.orm import Session

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _research_validation_support import build_c13_dataset  # noqa: E402

from qp.jobs.registry import JOBS, JobContext  # noqa: E402
from qp.models.market import TradingDay  # noqa: E402
from qp.research.dualengine import (  # noqa: E402
    SessionCalendar,
    evaluate_window,
    verify_observations,
)
from qp.research.dualengine.cli import main as dual_cli  # noqa: E402

CST = ZoneInfo("Asia/Shanghai")
DAY = dt.date(2020, 3, 31)


def _seed(engine, day: dt.date, is_open: bool) -> None:
    with Session(engine) as session:
        session.execute(delete(TradingDay).where(TradingDay.origin == "qp", TradingDay.date == day))
        session.add(TradingDay(origin="qp", date=day, is_open=is_open, source="dual_engine_test"))
        session.commit()


def _cleanup(engine) -> None:
    with Session(engine) as session:
        session.execute(delete(TradingDay).where(TradingDay.origin == "qp", TradingDay.source == "dual_engine_test"))
        session.commit()


def test_dual_engine_job_records_natural_observation_with_db_calendar(tmp_path, engine, monkeypatch):
    from qp.jobs.research import dual_engine_job

    fixture = build_c13_dataset(tmp_path, subdir="job-real")
    root = tmp_path / "dual-engine"
    monkeypatch.setenv("QP_DUAL_ENGINE_DATASET", str(fixture["out_dir"]))
    monkeypatch.setenv("QP_DUAL_ENGINE_ROOT", str(root))
    monkeypatch.setenv("QP_DUAL_ENGINE_WINDOW_START", DAY.isoformat())
    monkeypatch.setattr(
        "qp.jobs.research.now_cst",
        lambda: dt.datetime.combine(DAY, dt.time(18, 30), tzinfo=CST),
    )
    _seed(engine, DAY, True)
    try:
        result = dual_engine_job(JobContext(engine, 1, "research.dual_engine", trigger="timer"))
        assert result["ok"] is True
        assert result["date"] == DAY.isoformat()
        assert result["trigger"] == "natural"
        assert result["observation"]["status"] == "accepted"
        assert result["observation"]["experiment_id"].startswith("dual-20200331-natural-")
        assert result["window"]["status"] == "pending"
        assert result["window"]["observed_days"] == 1
        verified = verify_observations(root)
        assert verified["ok"] is True and verified["count"] == 1
        with Session(engine) as session:
            window = evaluate_window(
                root,
                calendar=SessionCalendar(session, origin="qp"),
                start=DAY,
                as_of=DAY,
            )
        assert window["status"] == "pending" and window["observed_days"] == 1
    finally:
        _cleanup(engine)


def test_dual_engine_job_closed_unknown_and_unconfigured_are_fail_closed(tmp_path, engine, monkeypatch):
    from qp.jobs.research import dual_engine_job

    root = tmp_path / "dual-engine"
    monkeypatch.setenv("QP_DUAL_ENGINE_ROOT", str(root))
    monkeypatch.setenv("QP_NATURAL_FREEZE_ROOT", str(tmp_path / "natural-freeze"))
    monkeypatch.delenv("QP_DUAL_ENGINE_DATASET", raising=False)
    _seed(engine, DAY, True)
    try:
        closed_day = dt.date(2020, 3, 28)  # Saturday; rows exist => weekend is explicitly closed
        monkeypatch.setattr(
            "qp.jobs.research.now_cst",
            lambda: dt.datetime.combine(closed_day, dt.time(18, 30), tzinfo=CST),
        )
        closed = dual_engine_job(JobContext(engine, 1, "research.dual_engine", trigger="timer"))
        assert closed["ok"] is True and closed["skipped"] == "market_closed"
        assert not (root / "experiments").exists()

        unknown_day = dt.date(2020, 4, 2)  # Thursday beyond covered qp rows => calendar_unknown
        monkeypatch.setattr(
            "qp.jobs.research.now_cst",
            lambda: dt.datetime.combine(unknown_day, dt.time(18, 30), tzinfo=CST),
        )
        unknown = dual_engine_job(JobContext(engine, 2, "research.dual_engine", trigger="timer"))
        assert unknown["ok"] is False
        assert unknown["error"] == "calendar_unknown"
        assert unknown["calendar"]["state"] == "unknown"
        assert not (root / "experiments").exists()

        monkeypatch.setattr(
            "qp.jobs.research.now_cst",
            lambda: dt.datetime.combine(DAY, dt.time(18, 30), tzinfo=CST),
        )
        missing = dual_engine_job(JobContext(engine, 3, "research.dual_engine", trigger="timer"))
        assert missing["ok"] is False and missing["error"] == "dataset_not_configured"
        assert not (root / "experiments").exists()
    finally:
        _cleanup(engine)


def test_dual_engine_job_manual_trigger_does_not_count_and_cli_paths(tmp_path, capsys, monkeypatch):

    fixture = build_c13_dataset(tmp_path, subdir="job-manual")
    root = tmp_path / "dual-engine"
    monkeypatch.setenv("QP_DUAL_ENGINE_ROOT", str(root))
    monkeypatch.setenv("QP_DUAL_ENGINE_DATASET", str(fixture["out_dir"]))
    monkeypatch.setattr(
        "qp.jobs.research.now_cst",
        lambda: dt.datetime.combine(DAY, dt.time(18, 30), tzinfo=CST),
    )
    # Manual job path requires a DB calendar row only for the calendar gate; use CLI direct below
    # to avoid sharing this DB-engine fixture between job and CLI paths.
    cli_rc = dual_cli(
        [
            "reconcile",
            "--dataset",
            str(fixture["out_dir"]),
            "--root",
            str(root),
            "--trigger",
            "manual",
        ]
    )
    assert cli_rc == 0
    reconciled = json.loads(capsys.readouterr().out)
    assert reconciled["ok"] is True and reconciled["status"] == "accepted"
    assert reconciled["trigger"] == "manual"
    assert dual_cli(["verify", "--root", str(root)]) == 0
    verified = json.loads(capsys.readouterr().out)
    assert verified["ok"] is True and verified["count"] == 1
    assert (
        dual_cli(
            [
                "window",
                "--root",
                str(root),
                "--dataset",
                str(fixture["out_dir"]),
                "--start",
                DAY.isoformat(),
                "--as-of",
                DAY.isoformat(),
            ]
        )
        == 2
    )
    window = json.loads(capsys.readouterr().out)
    assert window["status"] == "failed"
    assert window["manual_records_ignored"] == 1
    assert window["missing_days"] == [DAY.isoformat()]

    # Natural CLI on a historical dataset is rejected (cannot fake post-close execution day).
    assert (
        dual_cli(
            [
                "reconcile",
                "--dataset",
                str(fixture["out_dir"]),
                "--root",
                str(tmp_path / "natural-cli"),
                "--trigger",
                "natural",
            ]
        )
        == 1
    )
    natural = json.loads(capsys.readouterr().out)
    assert natural["ok"] is False


def test_dual_engine_timer_job_registration_and_env_example():
    from qp.jobs import research as _research_jobs  # noqa: F401

    assert "research.dual_engine" in JOBS
    assert "18:30" in (JOBS["research.dual_engine"].schedule_hint or "")
    deploy = Path(__file__).resolve().parents[2] / "deploy"
    timer = (deploy / "systemd" / "qp-research-dual-engine.timer").read_text(encoding="utf-8")
    assert "Unit=qp-job@research.dual_engine.service" in timer
    assert "18:30:00 Asia/Shanghai" in timer
    assert "Persistent=false" in timer
    env = (deploy / "qp.env.example").read_text(encoding="utf-8")
    for key in ("QP_DUAL_ENGINE_ROOT", "QP_DUAL_ENGINE_DATASET", "QP_DUAL_ENGINE_WINDOW_START"):
        assert f"{key}=" in env


def test_dual_engine_job_fails_when_window_failed(tmp_path, engine, monkeypatch):
    from qp.jobs.research import dual_engine_job

    fixture = build_c13_dataset(tmp_path, subdir="job-window-fail")
    root = tmp_path / "dual-engine"
    previous = dt.date(2020, 3, 30)
    monkeypatch.setenv("QP_DUAL_ENGINE_DATASET", str(fixture["out_dir"]))
    monkeypatch.setenv("QP_DUAL_ENGINE_ROOT", str(root))
    monkeypatch.setenv("QP_DUAL_ENGINE_WINDOW_START", previous.isoformat())
    monkeypatch.setattr(
        "qp.jobs.research.now_cst",
        lambda: dt.datetime.combine(DAY, dt.time(18, 30), tzinfo=CST),
    )
    _seed(engine, previous, True)
    _seed(engine, DAY, True)
    try:
        result = dual_engine_job(JobContext(engine, 1, "research.dual_engine", trigger="timer"))
        assert result["ok"] is False
        assert result["observation"]["status"] == "accepted"
        assert result["window"]["status"] == "failed"
        assert previous.isoformat() in result["window"]["missing_days"]
        assert "window failed" in result["error"]
    finally:
        _cleanup(engine)
