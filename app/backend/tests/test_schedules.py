"""The overview of jobs is read-only, even with stale job definitions."""

import datetime as dt
import subprocess
from pathlib import Path
from unittest.mock import Mock

import pytest
from sqlalchemy.orm import Session

from qp.api import schedules
from qp.api.main import ops_jobs
from qp.auth.sessions import create_service_token
from qp.models.ops import JobDef, JobRun

LEDGER = "research.import_ledger"
SHOW = """Unit=qp-job@research.import_ledger.service
TimersCalendar={ OnCalendar=Mon..Fri *-*-* 16:41:00 Asia/Shanghai ; next_elapse=Thu 2026-12-31 08:41:00 UTC }
TimersCalendar={ OnCalendar=Mon..Fri *-*-* 09:40:00 Asia/Shanghai ; next_elapse=Fri 2027-01-01 01:40:00 UTC }
NextElapseUSecRealtime=Thu 2026-12-31 08:41:00 UTC
Id=qp-research-ledger.timer
ActiveState=active
"""


def test_only_ops_read_can_query_timers(monkeypatch, engine, client):
    timers = Mock(return_value={})
    monkeypatch.setattr(schedules, "read_timers", timers)
    with Session(engine) as db:
        token = create_service_token(db, "test-report-only-schedules", ["reports:read"])
        db.commit()
    assert client.get("/api/ops/jobs").status_code == 401
    assert client.get("/api/ops/jobs", headers={"authorization": f"Bearer {token}"}).status_code == 403
    timers.assert_not_called()


def test_jobs_one_query_for_effective_timers_without_sync(monkeypatch, engine):
    run = Mock(return_value=subprocess.CompletedProcess([], 0, stdout=SHOW))
    monkeypatch.setattr(schedules.subprocess, "run", run)
    prior = dt.datetime(2026, 12, 31, 1, 40, tzinfo=dt.UTC)
    with Session(engine) as db:
        job = db.merge(JobDef(name=LEDGER, schedule_hint="every 10 min"))
        db.add(JobRun(job_name=LEDGER, status="succeeded", trigger="timer", started_at=prior))
        db.add(JobRun(job_name=LEDGER, status="skipped_locked", trigger="timer"))
        db.flush()
        row = next(row for row in ops_jobs(db=db) if row["name"] == LEDGER)
        assert row["last_started_at"] == prior
        assert row["schedule_source"] == "systemd"
        assert row["schedule_hint"] == "周一至周五 09:40、16:41"
        assert row["next_scheduled_at"] == dt.datetime(2026, 12, 31, 8, 41, tzinfo=dt.UTC)
        db.refresh(job)
        assert job.schedule_hint == "every 10 min"
        run.assert_called_once()
        assert run.call_args.args[0][:3] == ["/usr/bin/systemctl", "show", "qp-*.timer"]
        assert run.call_args.kwargs["env"]["TZ"] == "UTC"
        assert run.call_args.kwargs["timeout"] <= 2


def test_inactive_foreign_and_ambiguous_times():
    foreign = SHOW.replace("Id=qp-", "Id=other-")
    unrelated = SHOW.replace("Unit=qp-job@", "Unit=other@")
    assert not schedules._parse_timers(foreign + "\n" + unrelated)
    inactive = schedules._parse_timers(SHOW.replace("=active", "=inactive"))
    row = schedules.schedule(JobDef(name=LEDGER), inactive[LEDGER])
    assert row["schedule_source"] == "inactive"
    assert row["next_scheduled_at"] is None
    assert schedules._parse_timers(SHOW.replace(" UTC", " CST"))[LEDGER][0].next_at is None


@pytest.mark.parametrize("error", [PermissionError(), FileNotFoundError(), subprocess.TimeoutExpired("show", 1)])
def test_unavailable_manager_uses_current_reference(monkeypatch, error):
    monkeypatch.setattr(schedules.subprocess, "run", Mock(side_effect=error))
    timers = schedules.read_timers()
    row = schedules.schedule(JobDef(name=LEDGER, schedule_hint="every 10 min"), timers.get(LEDGER))
    assert row["schedule_source"] == "reference"
    assert row["schedule_hint"].startswith("Mon-Fri 09:40, 16:40 CST")
    assert row["next_scheduled_at"] is None


@pytest.mark.assets
@pytest.mark.parametrize("name", ["ledger", "phase2", "etf-score"])
def test_research_reference_matches_shipped_timer(name):
    unit = Path(__file__).resolve().parents[2] / "deploy" / "systemd" / f"qp-research-{name}.timer"
    lines = unit.read_text().splitlines()
    job = next(line.removeprefix("Unit=qp-job@").removesuffix(".service") for line in lines if line.startswith("Unit="))
    slots = [line.split()[2][:5] for line in lines if line.startswith("OnCalendar=Mon..Fri ")]
    assert slots
    assert schedules.schedule(JobDef(name=job), None)["schedule_hint"] == (
        f"Mon-Fri {', '.join(slots)} CST ({unit.name})"
    )
