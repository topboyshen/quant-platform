"""Telegram proxy outage and watchdog behavior, with synthetic UTC samples."""

import datetime as dt
import sys
from types import SimpleNamespace

import pytest
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from qp.jobs import JOBS
from qp.jobs import telegram_egress as tg
from qp.jobs.alert_rules import evaluate_alerts
from qp.jobs.inventory import evaluate, recovery_evidence
from qp.jobs.registry import JobContext
from qp.models.notify import Outbox
from qp.models.ops import Alert, HealthCheck
from qp.research.compare import _approved_ops_alert

START = dt.datetime(2026, 12, 11, 6, 50, tzinfo=dt.UTC)
FLAG = "QP_TELEGRAM_EGRESS_ENABLED"


def at(minute):
    return START + dt.timedelta(minutes=minute)


@pytest.fixture
def db(engine, monkeypatch):
    monkeypatch.setenv(FLAG, "1")
    with engine.connect() as conn:
        tx = conn.begin()
        with Session(conn) as s:
            s.execute(delete(HealthCheck).where(HealthCheck.check.in_((tg.CHECK, tg.WATCHDOG))))
            s.execute(delete(Alert).where(Alert.key.in_((tg.KEY, tg.STALE_KEY))))
            s.execute(delete(Outbox).where(Outbox.dedup_key.like("telegram.egress:%")))
            yield s
        tx.rollback()


def observe(db, minute, ok, **extra):
    return tg._record(db, minute + 100, at(minute), {"ok": ok, "ms": 1200, **extra})


def history(db, check=tg.CHECK):
    return list(db.scalars(select(HealthCheck).where(HealthCheck.check == check).order_by(HealthCheck.id)))


def recoveries(db):
    return list(db.scalars(select(Outbox).where(Outbox.dedup_key.like("telegram.egress:%"))))


def test_registered_job_disabled_then_measures_without_failing_job_or_leaking_routes(db, monkeypatch):
    sample = {"ok": False, "ms": 4000, "selected": "A", "degraded": True, "routes": [{"name": "A", "ok": False}]}
    priors = []
    dispatches = []

    def probe(previous):
        priors.append(previous)
        return sample

    def dispatch(engine, run_id):
        with Session(engine) as session:
            dispatches.append((run_id, tg._latest(session, tg.CHECK).detail.get("backup_delivery")))

    monkeypatch.setitem(sys.modules, "qp.collect.telegram_egress", SimpleNamespace(probe=probe))
    monkeypatch.setitem(sys.modules, "qp.notify.egress_dispatch", SimpleNamespace(dispatch_health=dispatch))
    monkeypatch.setattr(tg, "utcnow", lambda: START)
    ctx = JobContext(db.get_bind(), 10, tg.JOB)
    monkeypatch.delenv(FLAG)
    assert JOBS[tg.JOB].func(ctx)["skipped"] == "disabled"
    tg.check_heartbeat(db, 1, START)
    assert history(db) == history(db, tg.WATCHDOG) == []
    monkeypatch.setenv(FLAG, "1")
    result = JOBS[tg.JOB].func(ctx)
    assert result["ok"] and result["reachable"] is False and "routes" not in result
    (row,) = history(db)
    assert not row.ok and row.value == sample["ms"] and row.detail["routes"] == sample["routes"]
    assert row.job_run_id == 10
    assert JOBS[tg.JOB].func(ctx)["skipped"] == "duplicate_minute"
    monkeypatch.setattr(tg, "utcnow", lambda: at(1))
    assert JOBS[tg.JOB].func(JobContext(db.get_bind(), 11, tg.JOB))["event"] == "warning"
    assert priors == [None, {**row.detail, "sampled_at": START.isoformat(), "consecutive": True}]
    assert dispatches == [(11, "pending")]
    monkeypatch.setattr(tg, "utcnow", lambda: at(8))
    JOBS[tg.JOB].func(JobContext(db.get_bind(), 12, tg.JOB))
    assert priors[-1]["consecutive"] is False


def test_backup_dispatch_claims_one_committed_transition_even_on_replay(db, monkeypatch):
    from qp.notify import egress_dispatch

    calls = []

    def send(event, ref, text):
        calls.append((event, ref))
        return "sent"

    monkeypatch.setattr(egress_dispatch, "send_backup", send)
    monkeypatch.setitem(
        sys.modules, "qp.collect.telegram_egress", SimpleNamespace(probe=lambda previous: {"ok": False})
    )
    for minute in range(3):
        monkeypatch.setattr(tg, "utcnow", lambda m=minute: at(m))
        JOBS[tg.JOB].func(JobContext(db.get_bind(), 300 + minute, tg.JOB))
    egress_dispatch.dispatch_health(db.get_bind(), 301)
    triggered = history(db)[1]
    assert calls == [("warning", f"health:{triggered.id}")]
    assert triggered.detail["backup_delivery"] == "sent"


def test_outage_warning_critical_two_success_recovery_and_repeat_are_deduplicated(db):
    for m in range(8):
        observe(db, m, False)
    assert [h.detail["event"] for h in history(db)] == [None, "warning", None, None, None, "critical", None, None]
    assert recoveries(db) == []
    alert = tg._open(db, tg.KEY)
    assert alert.severity == "critical" and alert.last_seen_at == at(7)
    assert observe(db, 8, True)["event"] is None
    assert observe(db, 9, False)["event"] is None
    assert alert.severity == "critical" and alert.state == "firing"
    assert observe(db, 10, True)["event"] is None
    assert observe(db, 11, True)["event"] == "recovered"
    assert observe(db, 12, True)["event"] is None
    assert alert.state == "resolved" and alert.resolved_at == at(11)
    events = [row.detail for row in history(db) if row.detail["event"]]
    assert [event["incident_id"] for event in events] == [alert.id] * 3
    assert all(event["backup_delivery"] == "pending" for event in events)
    (row,) = recoveries(db)
    assert row.mode == "shadow" and row.recipient == "ops" and row.source_job_run_id == 111
    assert row.dedup_key == f"telegram.egress:recovered:{alert.id}"
    assert "14:50" in row.body and "critical" in row.body
    for m in range(13, 17):
        observe(db, m, m >= 15)
    assert len({r.dedup_key for r in recoveries(db)}) == 2


def test_degraded_backup_is_reachable_and_isolated_failure_never_pages(db):
    observe(db, 0, False)
    observe(db, 1, True, selected="B", degraded=True, routes=[{"name": "A", "ok": False}, {"name": "B", "ok": True}])
    observe(db, 2, False)
    assert not tg._open(db, tg.KEY) and not recoveries(db)
    assert history(db)[1].detail["degraded"] is True


def test_duplicates_gaps_and_invalid_observations_never_advance_the_streak(db):
    with pytest.raises(ValueError):
        observe(db, 0, "false")
    observe(db, 0, False)
    assert tg._record(db, 50, START + dt.timedelta(seconds=40), {"ok": False})["skipped"] == "duplicate_minute"
    assert observe(db, -1, False)["skipped"] == "duplicate_minute"
    assert observe(db, 100, False)["event"] is None
    assert observe(db, 101, False)["event"] == "warning"
    assert observe(db, 120, False)["event"] is None
    assert tg._open(db, tg.KEY).severity == "warning"
    observe(db, 121, True)
    observe(db, 130, True)
    assert tg._open(db, tg.KEY) and not recoveries(db)
    assert observe(db, 131, True)["event"] == "recovered"
    assert len(history(db)) == 7


def test_watchdog_detects_never_started_and_stale_without_resolving_outage(db):
    evaluate_alerts(db, 1, now=START)
    evaluate_alerts(db, 2, now=at(5))
    evaluate_alerts(db, 3, now=at(10))
    assert tg._open(db, tg.STALE_KEY).severity == "critical"
    assert [r.detail["event"] for r in history(db, tg.WATCHDOG)] == [None, "critical", None]
    observe(db, 11, False)
    observe(db, 12, False)
    tg.check_heartbeat(db, 4, at(13))
    assert tg._open(db, tg.STALE_KEY) is None and tg._open(db, tg.KEY)
    tg.check_heartbeat(db, 5, at(17))
    assert tg._open(db, tg.STALE_KEY) and tg._open(db, tg.KEY)
    assert [r.detail["event"] for r in history(db, tg.WATCHDOG)][-2:] == ["recovered", "critical"]
    assert all(r.detail.get("backup_delivery") == "pending" for r in history(db, tg.WATCHDOG) if r.detail["event"])


def test_inventory_handover_preserves_other_targets_and_existing_incident(db, monkeypatch):
    snap = {"egress": [{"target": t, "via_proxy": True, "ok": False} for t in ("telegram_api", "gstatic_204")]}
    assert [row[0] for row in evaluate(snap, [], 0)] == ["egress:gstatic_204"]
    keys = {tg.KEY, "egress:gstatic_204"}
    for row in snap["egress"]:
        row["ok"] = True
    assert recovery_evidence(snap, [], 0, keys) == {"egress:gstatic_204"}
    db.add(Alert(key=tg.KEY, state="firing", severity="warning", summary="legacy", created_at=START))
    assert observe(db, 1, True)["event"] is None
    assert observe(db, 2, True)["event"] == "recovered"
    monkeypatch.setenv(FLAG, "0")
    assert recovery_evidence(snap, [], 0, keys) == keys
    snap["egress"][0]["ok"] = False
    assert [row[0] for row in evaluate(snap, [], 0)] == [tg.KEY]


def test_r10_recovery_bound_to_source_and_exact_incident_id():
    key = "telegram.egress:recovered:431"
    assert _approved_ops_alert(tg.JOB, key)
    for source in ("research.import_ledger", "ops.inventory", "ops.healthcheck"):
        assert not _approved_ops_alert(source, key)
    for bad in ("", "0", "00", "-1", "1:2", "unknown", "１２"):
        assert not _approved_ops_alert(tg.JOB, "telegram.egress:recovered:" + bad)
    assert not _approved_ops_alert(tg.JOB, "alert:egress:telegram_api:20261211T1450")


def test_missing_backups_are_visible_even_when_production_entry_works(db):
    observe(db, 0, True, healthy_routes=1)
    observe(db, 1, True, healthy_routes=3, control_error="ValueError")
    observe(db, 2, True, healthy_routes=2)
    observe(db, 3, True, healthy_routes=3, independent_ok=False)
    observe(db, 4, True, healthy_routes=2, independent_ok=True)
    rows = history(db, "telegram.egress.routes")
    assert [(row.ok, row.value) for row in rows] == [(False, 1), (False, 3), (True, 2), (False, 3), (True, 2)]
    assert not tg._open(db, tg.KEY)
