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

from _dual_engine_provenance_support import make_provenance  # noqa: E402
from _research_validation_support import build_c13_dataset  # noqa: E402

from qp.jobs.registry import JOBS, JobContext  # noqa: E402
from qp.models.market import TradingDay  # noqa: E402
from qp.models.ops import JobRun  # noqa: E402
from qp.research.dualengine import (  # noqa: E402
    SessionCalendar,
    evaluate_window,
    verify_observations,
)
from qp.research.dualengine.cli import main as dual_cli  # noqa: E402

CST = ZoneInfo("Asia/Shanghai")
DAY = dt.date(2020, 3, 31)


def _scheduled_fixture(tmp_path: Path, subdir: str) -> dict:
    return build_c13_dataset(
        tmp_path,
        subdir=subdir,
        code_version={
            "natural_build": "natural-daily-freeze.v1",
            "schedule_provenance": make_provenance(DAY, role="freeze"),
        },
    )


def _patch_systemd(monkeypatch) -> None:
    monkeypatch.setattr(
        "qp.research.dualengine.provenance.verify_systemd_schedule",
        lambda role, **kwargs: make_provenance(DAY, role=role),
    )


def _seed(engine, day: dt.date, is_open: bool) -> None:
    with Session(engine) as session:
        session.execute(delete(TradingDay).where(TradingDay.origin == "qp", TradingDay.date == day))
        session.add(TradingDay(origin="qp", date=day, is_open=is_open, source="dual_engine_test"))
        session.commit()


def _cleanup(engine) -> None:
    with Session(engine) as session:
        session.execute(delete(TradingDay).where(TradingDay.origin == "qp", TradingDay.source == "dual_engine_test"))
        session.execute(delete(JobRun).where(JobRun.job_name.in_(("research.freeze_daily", "research.dual_engine"))))
        session.commit()


def _seed_freeze_receipt(engine, fixture, day: dt.date = DAY) -> None:
    manifest = fixture["dataset"].manifest
    with Session(engine) as session:
        session.add(
            JobRun(
                job_name="research.freeze_daily",
                status="succeeded",
                trigger="timer",
                result={
                    "ok": True,
                    "date": day.isoformat(),
                    "as_of": day.isoformat(),
                    "dataset_id": manifest["dataset_id"],
                    "content_sha256": manifest["content_sha256"],
                    "manifest_sha256": fixture["dataset"].manifest_sha256,
                    "schedule_provenance": make_provenance(day, role="freeze"),
                },
            )
        )
        session.commit()


def test_dual_engine_job_records_natural_observation_with_db_calendar(tmp_path, engine, monkeypatch):
    from qp.jobs.research import dual_engine_job

    fixture = _scheduled_fixture(tmp_path, "job-real")
    _patch_systemd(monkeypatch)
    _seed_freeze_receipt(engine, fixture)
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

    fixture = _scheduled_fixture(tmp_path, "job-window-fail")
    _patch_systemd(monkeypatch)
    _seed_freeze_receipt(engine, fixture)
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


def test_dual_engine_job_rejects_manual_start_and_unverified_freeze_dataset(tmp_path, engine, monkeypatch):
    from qp.jobs.research import dual_engine_job
    from qp.research.dualengine import provenance as provenance_module

    monkeypatch.setattr(
        "qp.jobs.research.now_cst",
        lambda: dt.datetime.combine(DAY, dt.time(18, 30), tzinfo=CST),
    )
    _seed(engine, DAY, True)
    try:
        # A dataset built without verified freeze schedule provenance is never natural evidence.
        fixture = build_c13_dataset(tmp_path, subdir="job-unverified-freeze")
        root = tmp_path / "dual-engine-unverified"
        monkeypatch.setenv("QP_DUAL_ENGINE_DATASET", str(fixture["out_dir"]))
        monkeypatch.setenv("QP_DUAL_ENGINE_ROOT", str(root))
        _patch_systemd(monkeypatch)
        rejected = dual_engine_job(JobContext(engine, 10, "research.dual_engine", trigger="timer"))
        assert rejected["ok"] is False
        assert rejected["error"] == "dataset_provenance_failed"
        assert not (root / "natural_claims").exists()
        assert not (root / "experiments").exists()

        # A manual `systemctl start` whose timer never fired is rejected before any claim.
        scheduled = _scheduled_fixture(tmp_path, "job-manual-start")
        root_manual = tmp_path / "dual-engine-manual-start"
        monkeypatch.setenv("QP_DUAL_ENGINE_DATASET", str(scheduled["out_dir"]))
        monkeypatch.setenv("QP_DUAL_ENGINE_ROOT", str(root_manual))
        failed_evidence = {
            **make_provenance(DAY, role="dual"),
            "verified": False,
            "errors": [{"code": "timer_never_triggered", "message": "timer LastTriggerUSec is empty"}],
        }
        monkeypatch.setattr(
            provenance_module,
            "verify_systemd_schedule",
            lambda role, **kwargs: failed_evidence if role == "dual" else make_provenance(DAY, role="freeze"),
        )
        manual_start = dual_engine_job(JobContext(engine, 11, "research.dual_engine", trigger="timer"))
        assert manual_start["ok"] is False
        assert manual_start["error"] == "schedule_provenance_failed"
        assert not (root_manual / "natural_claims").exists()
        assert not (root_manual / "experiments").exists()

        # Dataset provenance for a different business day is rejected as well.
        wrong_day_fixture = build_c13_dataset(
            tmp_path,
            subdir="job-wrong-day-freeze",
            code_version={
                "natural_build": "natural-daily-freeze.v1",
                "schedule_provenance": make_provenance(DAY - dt.timedelta(days=1), role="freeze"),
            },
        )
        root_wrong = tmp_path / "dual-engine-wrong-day"
        monkeypatch.setenv("QP_DUAL_ENGINE_DATASET", str(wrong_day_fixture["out_dir"]))
        monkeypatch.setenv("QP_DUAL_ENGINE_ROOT", str(root_wrong))
        _patch_systemd(monkeypatch)
        wrong_day = dual_engine_job(JobContext(engine, 12, "research.dual_engine", trigger="timer"))
        assert wrong_day["ok"] is False
        assert wrong_day["error"] == "dataset_provenance_failed"
        assert not (root_wrong / "natural_claims").exists()
    finally:
        _cleanup(engine)


def test_freeze_daily_job_requires_schedule_provenance_and_embeds_dataset_evidence(tmp_path, engine, monkeypatch):
    from qp.jobs.research import freeze_daily_job
    from qp.research.dualengine import provenance as provenance_module

    _seed(engine, DAY, True)
    natural_root = tmp_path / "natural-freeze"
    monkeypatch.setenv("QP_NATURAL_FREEZE_ROOT", str(natural_root))
    monkeypatch.setattr(
        "qp.jobs.research.now_cst",
        lambda: dt.datetime.combine(DAY, dt.time(18, 16), tzinfo=CST),
    )
    failed_evidence = {
        **make_provenance(DAY, role="freeze"),
        "verified": False,
        "errors": [{"code": "timer_never_triggered", "message": "timer LastTriggerUSec is empty"}],
    }
    monkeypatch.setattr(
        provenance_module,
        "verify_systemd_schedule",
        lambda role, **kwargs: failed_evidence,
    )
    try:
        rejected = freeze_daily_job(JobContext(engine, 20, "research.freeze_daily", trigger="timer"))
        assert rejected["ok"] is False
        assert rejected["error"] == "schedule_provenance_failed"
        assert not (natural_root / "datasets").exists()

        fixture = _scheduled_fixture(tmp_path, "freeze-job-ok")
        calls: dict = {}

        def fake_build(**kwargs):
            calls.update(kwargs)
            return {
                "ok": True,
                "reused": False,
                "path": str(fixture["out_dir"]),
                "dataset_id": "fixture",
                "content_sha256": "0" * 64,
                "manifest_sha256": "1" * 64,
                "as_of": DAY.isoformat(),
                "window_start": "2020-01-02",
                "tables": {},
                "events": 0,
                "warnings": [],
            }

        monkeypatch.setattr("qp.research.natural.build_daily_natural_dataset", fake_build)
        verified_evidence = make_provenance(DAY, role="freeze")
        monkeypatch.setattr(
            provenance_module,
            "verify_systemd_schedule",
            lambda role, **kwargs: verified_evidence,
        )
        accepted = freeze_daily_job(JobContext(engine, 21, "research.freeze_daily", trigger="timer"))
        assert accepted["ok"] is True
        assert calls["schedule_provenance"] == verified_evidence
        assert accepted["schedule_provenance"] == verified_evidence
        assert accepted["dataset_provenance"]["ok"] is True
    finally:
        _cleanup(engine)
