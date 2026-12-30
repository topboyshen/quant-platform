"""Daily freezes are independent of the retired observation jobs."""

from __future__ import annotations

import datetime as dt
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import delete
from sqlalchemy.orm import Session

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _dual_engine_provenance_support import make_provenance  # noqa: E402
from _research_validation_support import build_c13_dataset  # noqa: E402

from qp.jobs.registry import JOBS, JobContext  # noqa: E402
from qp.models.market import TradingDay  # noqa: E402
from qp.models.ops import JobRun  # noqa: E402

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


def test_no_observation_jobs_or_new_daily_credits():
    import qp.jobs.research
    import qp.jobs.signals

    assert "research.freeze_daily" in JOBS
    assert "signals.chain_snapshot" in JOBS
    assert "signals.acceptance" in JOBS
    assert "research.dual_engine" not in JOBS
    assert "signals.chain_window" not in JOBS
    assert not hasattr(qp.jobs.research, "dual_engine_job")
    assert not hasattr(qp.jobs.signals, "chain_window_job")


@pytest.mark.assets
def test_observation_schedulers_and_example_config_are_gone():
    deploy = Path(__file__).resolve().parents[2] / "deploy"
    assert "QP_DUAL_ENGINE_" not in (deploy / "qp.env.example").read_text()
    timers = {p.name for p in (deploy / "systemd").glob("*.timer")}
    assert {
        "qp-signals-acceptance.timer",
        "qp-research-freeze-daily.timer",
        "qp-signals-chain-snapshot.timer",
    } <= timers
    assert not {"qp-signals-chain-window.timer", "qp-research-dual-engine.timer"} & timers
    assert not any((deploy / "observation" / name).exists() for name in ("observe", "review.py", "daily-check.py"))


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
