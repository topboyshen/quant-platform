"""M7.1 overview API: business read model and scope inheritance."""

from __future__ import annotations

import datetime as dt

import pytest
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from qp.jobs.reviews import append_review
from qp.models.market import HealthResult, QlibStatus, TradingDay
from qp.models.notify import DeliveryAttempt, Outbox
from qp.models.ops import Alert, JobRun
from qp.models.reports import Report
from qp.models.research import EtfScore, EtfScoreRun
from qp.models.signals import EodRun
from qp.research.etf_score import CODES

DAY = dt.date(2026, 11, 23)
NOW = dt.datetime(2026, 11, 23, 18, 15, tzinfo=dt.timezone(dt.timedelta(hours=8)))


def cleanup(engine) -> None:
    with Session(engine) as session:
        for model in (HealthResult, QlibStatus, TradingDay, EodRun, Report, JobRun, DeliveryAttempt, Outbox, Alert):
            session.execute(delete(model))
        session.execute(delete(EtfScore))
        session.execute(delete(EtfScoreRun))
        session.commit()


def _add_job(session: Session, name: str, result: dict, *, status: str = "succeeded") -> JobRun:
    row = JobRun(
        job_name=name,
        status=status,
        trigger="timer",
        started_at=NOW,
        finished_at=NOW,
        result=result,
    )
    session.add(row)
    session.flush()
    return row


def seed(engine, *, manual: bool = False) -> None:
    with Session(engine) as session:
        session.add(TradingDay(origin="qp", date=DAY, is_open=True, source="test"))
        session.add(
            HealthResult(
                run_at=NOW,
                check="db",
                status="ok",
                summary="",
            )
        )
        session.add(
            HealthResult(
                run_at=NOW,
                check="qlib",
                status="ok",
                summary="",
            )
        )
        session.add(QlibStatus(kind="catalog", at=NOW, data={"latest_eod": DAY.isoformat()}))
        session.add(
            EodRun(
                run_id=9001,
                decision_date=DAY,
                attempt_no=1,
                status="success",
                decision_outcome="blocked",
                target_count=40,
                evaluated_count=40,
                failed_count=0,
                signal_count=1,
                allowed_signal_count=0,
                blocked_signal_count=1,
                started_at=NOW.replace(hour=15, minute=30),
                finished_at=NOW.replace(hour=15, minute=31),
            )
        )
        _add_job(
            session,
            "market.health",
            {"checks": {"db": "ok", "qlib.current": "ok"}, "alerts": {"firing": 0}},
        )
        acceptance = _add_job(
            session,
            "signals.acceptance",
            {
                "date": DAY.isoformat(),
                "verdict": "PASS",
                "run_quality": "manual_recovered" if manual else "natural",
                "natural_pass": not manual,
            },
        )
        slot = NOW.replace(hour=17, minute=50)
        acceptance.started_at = acceptance.finished_at = slot
        acceptance.result = {
            **acceptance.result,
            "ok": True,
            "formal_evaluation": True,
            "evaluation_run_id": acceptance.id,
            "generated_at": slot.isoformat(),
            "checks": [{"id": "A1_run", "status": "PASS", "metrics": {"run_id": 9001}}],
        }
        _add_job(session, "research.compare", {"overall": "PASS"})
        for horizon, version in ((20, "qp-etf-lgbm20-v1-test"), (5, "qp-etf-lgbm5-v1-test")):
            run = EtfScoreRun(
                model_version=version,
                model_sha256="a" * 64,
                data_cutoff=DAY,
                label_horizon=horizon,
                metrics={},
                notes="test",
            )
            session.add(run)
            session.flush()
            for rank, code in enumerate(sorted(CODES), start=1):
                session.add(
                    EtfScore(
                        run_id=run.id,
                        code=code,
                        name=code,
                        score=1.0 / rank,
                        rank=rank,
                        eligible=True,
                        reason="ok",
                    )
                )
        daily = Outbox(
            channel="telegram",
            recipient="signals",
            dedup_key=f"watchdog:{DAY.isoformat()}:daily",
            subject="daily",
            body="{}",
            mode="live",
            status="sent",
            created_at=NOW,
        )
        session.add(daily)
        session.flush()
        session.add(
            DeliveryAttempt(
                outbox_id=daily.id,
                at=NOW,
                mode="live",
                ok=True,
                detail={"attempt": 1, "message_id": 5001},
            )
        )
        session.add(
            Report(
                kind="daily_research_summary",
                business_date=DAY,
                version=1,
                status="frozen",
                content_sha256="b" * 64,
                payload={},
            )
        )
        session.commit()


def _token(engine, scopes: list[str]) -> str:
    import uuid

    from qp.auth.sessions import create_service_token

    with Session(engine) as s:
        tok = create_service_token(s, f"m7-overview-{uuid.uuid4().hex[:8]}", scopes)
        s.commit()
    return tok


def _get(client, engine, scopes: list[str]) -> dict:
    response = client.get("/api/overview", headers={"authorization": f"Bearer {_token(engine, scopes)}"})
    assert response.status_code == 200, response.text
    return response.json()


def test_overview_missing_calendar_is_unknown_not_holiday(engine, client, monkeypatch):
    monkeypatch.setattr("qp.api.overview._now", lambda: NOW)
    monkeypatch.setattr("qp.research.etf_score.expected_session", lambda _: DAY)
    cleanup(engine)
    try:
        seed(engine)
        with Session(engine) as session:
            session.execute(delete(TradingDay))
            session.commit()
        data = _get(client, engine, ["ops:read", "signals:read", "market:read", "research:read", "reports:read"])
        assert data["session"] == "calendar_unknown"
        assert data["session_label"] == "日历未知"
        assert data["business_date"] == DAY.isoformat()
    finally:
        cleanup(engine)


def test_overview_returns_business_modules(engine, client, monkeypatch):
    monkeypatch.setattr("qp.api.overview._now", lambda: NOW)
    monkeypatch.setattr("qp.research.etf_score.expected_session", lambda _: DAY)
    cleanup(engine)
    try:
        seed(engine)
        data = _get(
            client,
            engine,
            ["ops:read", "signals:read", "market:read", "research:read", "reports:read"],
        )
        assert data["business_date"] == DAY.isoformat()
        assert data["session"] == "closed"
        assert data["version"]
        assert data["modules"]["market"]["status"] == "ok"
        assert data["modules"]["signals"]["status"] == "ok"
        assert data["modules"]["signals"]["metrics"]["acceptance_verdict"] == "PASS"
        assert data["modules"]["research"]["status"] == "ok"
        assert data["modules"]["research"]["metrics"]["feeds"]["20d"]["eligible"] == len(CODES)
        assert data["modules"]["reports"]["status"] == "ok"
        assert data["modules"]["reports"]["metrics"]["daily"]["message_id"] == 5001
        assert data["modules"]["reports"]["metrics"]["daily"]["receipt_status"] == "unknown"
        assert (
            data["modules"]["reports"]["evidence"]["daily_outbox_id"]
            == data["modules"]["reports"]["metrics"]["daily"]["id"]
        )
        assert data["modules"]["reports"]["metrics"]["latest_archive_date"] == DAY.isoformat()
        assert data["pending"] == []
        assert data["recent_quality"][-1]["run_quality"] == "natural"
    finally:
        cleanup(engine)


@pytest.mark.parametrize(
    ("state", "expected", "gaps"),
    [
        ("sent", "ok", []),
        ("pending", "warning", ["daily_notification_pending"]),
        ("failed", "failed", ["daily_notification_failed"]),
        (None, "warning", ["daily_notification_missing"]),
    ],
)
def test_daily_evidence_is_scoped_to_current_outbox_without_archive(engine, client, monkeypatch, state, expected, gaps):
    monkeypatch.setattr("qp.api.overview._now", lambda: NOW)
    cleanup(engine)
    try:
        with Session(engine) as db:
            db.add(TradingDay(origin="qp", date=DAY, is_open=True, source="test"))
            current_id = None
            for date, status in [(DAY, state), (DAY - dt.timedelta(days=1), "sent")]:
                if not status:
                    continue
                row = Outbox(
                    channel="telegram",
                    recipient="signals",
                    dedup_key=f"daily-combined:{date}",
                    subject="private subject",
                    body="private content",
                    mode="live",
                    status=status,
                    created_at=NOW,
                )
                db.add(row)
                db.flush()
                if date == DAY:
                    current_id = row.id
            db.commit()
        data = _get(client, engine, ["reports:read"])
        reports = data["modules"]["reports"]
        assert "private" not in str(data)
        assert not data["modules"]["ops"]["available"]
        assert reports["status"] == expected and reports["gaps"] == gaps
        assert reports["metrics"]["archive_reports"] == 0
        assert reports["metrics"]["latest_archive_date"] is None
        assert reports["metrics"]["combined"] == bool(state)
        assert reports["evidence"] == {
            "api": "/api/overview",
            "source": "notify.outbox",
            "business_date": DAY.isoformat(),
            "daily_outbox_id": current_id,
            "etf_outbox_id": current_id,
        }
        denied = _get(client, engine, ["market:read"])
        assert denied["modules"]["reports"] == {"available": False, "required_scope": "reports:read"}
        assert "outbox_id" not in str(denied)
        monkeypatch.setattr("qp.api.overview._now", lambda: NOW.replace(hour=17, minute=39))
        before = _get(client, engine, ["reports:read"])["modules"]["reports"]
        assert before["status"] == "pending" and not before["gaps"]
        assert before["status_label"] == "未到核对时间"
        expected_summary = {
            "sent": "日报已发送",
            "pending": "日报等待发送",
            "failed": "日报发送失败",
            None: "今日日报尚未到点",
        }[state]
        assert before["summary"] == expected_summary
    finally:
        cleanup(engine)


@pytest.mark.parametrize(
    ("job_status", "verdict", "status", "gap"),
    [
        (None, None, "warning", "missing"),
        ("failed", None, "failed", "failed"),
        ("blocked", "PASS", "warning", "blocked"),
        ("running", None, "warning", "incomplete"),
        ("succeeded", "BLOCKED", "warning", "blocked"),
        ("succeeded", "FAIL", "failed", "fail"),
        ("succeeded", "WARN", "warning", "warn"),
        ("succeeded", None, "warning", "unverified"),
        ("succeeded", "PASS", "warning", "stale"),
    ],
)
def test_overview_research_requires_completed_current_pass(
    engine, client, monkeypatch, job_status, verdict, status, gap
):
    monkeypatch.setattr("qp.research.etf_score.expected_session", lambda _: DAY)
    cleanup(engine)
    try:
        seed(engine)
        with Session(engine) as session:
            session.execute(delete(JobRun).where(JobRun.job_name == "research.compare"))
            if job_status:
                result = {"overall": verdict} if verdict else {}
                if verdict == "FAIL":
                    result.update(business_overall="PASS", notification_overall="FAIL")
                row = _add_job(session, "research.compare", result, status=job_status)
                if gap == "stale":
                    row.started_at = row.finished_at = NOW - dt.timedelta(days=1)
                if job_status == "running":
                    row.finished_at = None
            session.commit()
        monkeypatch.setattr("qp.api.overview._now", lambda: NOW.replace(minute=9))
        before = _get(client, engine, ["research:read"])["modules"]["research"]
        assert before["status"] == "pending" and not before["gaps"]
        monkeypatch.setattr("qp.api.overview._now", lambda: NOW)
        data = _get(client, engine, ["research:read"])
        card = data["modules"]["research"]
        assert card["status"] == status and card["gaps"] == [f"research_compare_{gap}"]
        assert card["metrics"]["compare_status"] == job_status
        assert [item["id"] for item in data["pending"]] == [f"research:research_compare_{gap}"]
        if verdict == "FAIL":
            assert card["metrics"]["business_overall"] == "PASS"
            assert card["metrics"]["notification_overall"] == "FAIL"
    finally:
        cleanup(engine)


@pytest.fixture
def research_overview(engine, client, monkeypatch):
    cleanup(engine)
    try:
        seed(engine)

        def card(now=NOW):
            monkeypatch.setattr("qp.api.overview._now", lambda: now)
            return _get(client, engine, ["research:read"])["modules"]["research"]

        yield card
    finally:
        cleanup(engine)


def test_research_requires_a_daily_timer_even_after_manual_pass(engine, research_overview):
    with Session(engine) as session:
        row = session.scalars(select(JobRun).where(JobRun.job_name == "research.compare")).one()
        row.trigger = "manual"
        row.started_at = row.finished_at = NOW.replace(hour=9)
        session.commit()
    assert research_overview(NOW.replace(minute=10, second=29))["status"] == "pending"
    card = research_overview(NOW.replace(minute=10, second=30))
    assert card["status"] == "warning" and card["gaps"] == ["research_compare_missing"]
    assert card["evidence"]["compare_job_run_id"] is None


def test_research_manual_retry_cannot_replace_or_recover_first_timer(engine, client, research_overview):
    with Session(engine) as session:
        first = session.scalars(select(JobRun).where(JobRun.job_name == "research.compare")).one()
        first.started_at = first.finished_at = NOW.replace(minute=11)
        first.result = {"overall": "FAIL"}
        first_id = first.id
        _add_job(session, "research.compare", {"overall": "PASS"}).trigger = "manual"
        session.commit()
    card = research_overview()
    assert card["status"] == "failed" and card["evidence"]["compare_job_run_id"] == first_id
    assert not _get(client, engine, ["research:read"])["same_day_failures"]
    with Session(engine) as session:
        _add_job(session, "research.compare", {"overall": "PASS"})
        session.commit()
    assert research_overview()["status"] == "failed"


@pytest.mark.parametrize(
    ("start", "finish", "gap"),
    [
        (NOW.replace(minute=9), NOW, "unscheduled"),
        (NOW.replace(minute=11), NOW, None),
        (NOW, None, "incomplete"),
        (NOW, NOW.replace(minute=14), "incomplete"),
        (NOW, NOW.replace(minute=16), "incomplete"),
    ],
)
def test_research_timer_must_finish_after_scheduled_start(engine, research_overview, start, finish, gap):
    with Session(engine) as session:
        row = session.scalars(select(JobRun).where(JobRun.job_name == "research.compare")).one()
        row.started_at, row.finished_at = start, finish
        session.commit()
    card = research_overview()
    assert card["gaps"] == ([f"research_compare_{gap}"] if gap else [])
    assert card["status"] == ("warning" if gap else "ok")


def test_research_timer_runs_on_closed_days_but_scores_use_last_open_session(engine, research_overview):
    tomorrow = NOW + dt.timedelta(days=1)
    with Session(engine) as session:
        session.add(TradingDay(origin="qp", date=tomorrow.date(), is_open=False, source="test"))
        session.commit()
    assert research_overview(tomorrow)["gaps"] == ["research_compare_stale"]
    with Session(engine) as session:
        row = _add_job(session, "research.compare", {"overall": "PASS"})
        row.started_at = row.finished_at = tomorrow
        session.commit()
    assert research_overview(tomorrow)["status"] == "ok"


@pytest.mark.parametrize("damage", ["empty", "missing_code", "duplicate_rank", "missing_value"])
def test_research_rechecks_stored_score_details(engine, research_overview, damage):
    with Session(engine) as session:
        rows = session.scalars(select(EtfScore).join(EtfScoreRun).where(EtfScoreRun.label_horizon == 5)).all()
        if damage == "empty":
            session.execute(delete(EtfScore))
        elif damage == "missing_code":
            session.delete(rows[0])
        elif damage == "duplicate_rank":
            rows[0].rank = rows[1].rank
        else:
            rows[0].score = None
        session.commit()
    card = research_overview()
    expected = ["score_20d_incomplete", "score_5d_incomplete"] if damage == "empty" else ["score_5d_incomplete"]
    assert card["status"] == "warning" and card["gaps"] == expected


def test_overview_filters_domains_by_scope(engine, client, monkeypatch):
    monkeypatch.setattr("qp.api.overview._now", lambda: NOW)
    monkeypatch.setattr("qp.research.etf_score.expected_session", lambda _: DAY)
    cleanup(engine)
    try:
        seed(engine)
        data = _get(client, engine, ["signals:read"])
        assert data["modules"]["signals"]["available"] is True
        assert data["modules"]["market"]["available"] is False
        assert data["modules"]["research"]["available"] is False
        assert data["modules"]["ops"]["available"] is False
        assert data["modules"]["market"]["required_scope"] == "market:read"
        assert data["modules"]["signals"]["metrics"]["run_id"] == 9001
    finally:
        cleanup(engine)


def test_overview_marks_manual_recovery_as_pending(engine, client, monkeypatch):
    monkeypatch.setattr("qp.api.overview._now", lambda: NOW)
    monkeypatch.setattr("qp.research.etf_score.expected_session", lambda _: DAY)
    cleanup(engine)
    try:
        seed(engine, manual=True)
        data = _get(client, engine, ["signals:read"])
        assert data["modules"]["signals"]["metrics"]["run_quality"] == "manual_recovered"
        assert any(issue["id"] == "signals:manual_recovery" for issue in data["pending"])
        assert any(
            row["business_date"] == DAY.isoformat() and row["run_quality"] == "manual_recovered"
            for row in data["recent_quality"]
        )
    finally:
        cleanup(engine)


def test_overview_outbox_manual_source_is_not_natural(engine):
    from qp.api.overview import _outbox_summary

    cleanup(engine)
    try:
        with Session(engine) as session:
            job = JobRun(
                job_name="signals.watchdog",
                status="succeeded",
                trigger="manual",
                started_at=NOW,
                finished_at=NOW,
                result={},
            )
            session.add(job)
            session.flush()
            outbox = Outbox(
                channel="telegram",
                recipient="signals",
                dedup_key=f"watchdog:{DAY.isoformat()}:daily",
                subject="daily",
                body="{}",
                mode="live",
                status="sent",
                created_at=NOW,
                source_job_run_id=job.id,
            )
            session.add(outbox)
            session.flush()
            session.add(DeliveryAttempt(outbox_id=outbox.id, at=NOW, mode="live", ok=True, detail={"attempt": 1}))
            session.commit()
            summary = _outbox_summary(session, outbox)
        assert summary["recovery"] == "manual"
        assert summary["execution_source"] == "manual"
        assert summary["recovery_basis"] == "execution_source"
        assert summary["first_attempt_ok"] is True
    finally:
        cleanup(engine)


def test_overview_requires_auth(client):
    assert client.get("/api/overview").status_code == 401


def test_retired_chain_receipts_neither_block_signals_nor_certify_data_quality(engine, client, monkeypatch):
    monkeypatch.setattr("qp.api.overview._now", lambda: NOW)
    cleanup(engine)
    try:
        seed(engine)
        with Session(engine) as session:
            _add_job(session, "signals.chain_window", {"verdict": "FAIL", "rows": []})
            session.commit()
        data = _get(client, engine, ["signals:read"])
        signals = data["modules"]["signals"]
        assert signals["status"] == "ok"
        assert "chain_window" not in signals["metrics"]
        assert "chain_window_job_run_id" not in signals["evidence"]
        assert all("chain_window" not in row for row in data["recent_quality"])
        with Session(engine) as session:
            session.execute(delete(JobRun).where(JobRun.job_name == "signals.acceptance"))
            session.commit()
        data = _get(client, engine, ["signals:read"])
        assert "acceptance_missing" in data["modules"]["signals"]["gaps"]
    finally:
        cleanup(engine)


def test_overview_marks_same_day_recovered_failures(engine, client, monkeypatch):
    monkeypatch.setattr("qp.api.overview._now", lambda: NOW)
    monkeypatch.setattr("qp.research.etf_score.expected_session", lambda _: DAY)
    cleanup(engine)
    try:
        with Session(engine) as session:
            session.add(
                JobRun(
                    job_name="research.compare",
                    status="succeeded",
                    trigger="test",
                    started_at=NOW - dt.timedelta(hours=1),
                    result={"overall": "FAIL"},
                )
            )
            session.commit()
        seed(engine)
        data = _get(client, engine, ["signals:read", "research:read"])
        matched = [item for item in data["same_day_failures"] if item["job_name"] == "research.compare"]
        assert matched and matched[0]["result_failed"] is True
        assert matched[0]["status"] == "succeeded"
        assert matched[0]["recovered_by_run_id"]
    finally:
        cleanup(engine)


def test_research_recovery_requires_a_completed_pass(engine, client, monkeypatch):
    monkeypatch.setattr("qp.api.overview._now", lambda: NOW)
    cleanup(engine)
    try:
        with Session(engine) as session:
            session.add(TradingDay(origin="qp", date=DAY, is_open=True, source="test"))
            blocked = _add_job(session, "research.compare", {"overall": "BLOCKED"})
            _add_job(session, "research.compare", {})
            blocked_id = blocked.id
            session.commit()
        assert not _get(client, engine, ["research:read"])["same_day_failures"]
        with Session(engine) as session:
            recovered_id = _add_job(session, "research.compare", {"overall": "PASS"}).id
            session.commit()
        (failure,) = _get(client, engine, ["research:read"])["same_day_failures"]
        assert failure["run_id"] == blocked_id
        assert failure["recovered_by_run_id"] == recovered_id
    finally:
        cleanup(engine)


def test_overview_hides_only_explicitly_acknowledged_same_day_failures(engine, client, monkeypatch):
    monkeypatch.setattr("qp.api.overview._now", lambda: NOW)
    monkeypatch.setattr("qp.research.etf_score.expected_session", lambda _: DAY)
    cleanup(engine)
    try:
        with Session(engine) as session:
            acknowledged = JobRun(
                job_name="research.compare",
                status="succeeded",
                trigger="timer",
                started_at=NOW - dt.timedelta(hours=2),
                result={"overall": "FAIL"},
            )
            reviewed_only = JobRun(
                job_name="research.compare",
                status="succeeded",
                trigger="timer",
                started_at=NOW - dt.timedelta(hours=1),
                result={"overall": "FAIL"},
            )
            session.add_all([acknowledged, reviewed_only])
            session.flush()
            session.add(
                JobRun(
                    job_name="research.compare",
                    status="succeeded",
                    trigger="manual",
                    started_at=NOW - dt.timedelta(minutes=30),
                    result={"overall": "PASS"},
                )
            )
            session.flush()
            append_review(
                session,
                original_run_id=acknowledged.id,
                reviewer="test",
                reason="pre-fix false failure",
                fields={"same_day_failure": "acknowledged"},
                now=NOW,
            )
            append_review(
                session,
                original_run_id=reviewed_only.id,
                reviewer="test",
                reason="reviewed without acknowledgement",
                fields={"same_day_failure": "reviewed"},
                now=NOW,
            )
            session.commit()
            acknowledged_id, reviewed_only_id = acknowledged.id, reviewed_only.id
        seed(engine)
        data = _get(client, engine, ["signals:read", "research:read"])
        visible = {item["run_id"] for item in data["same_day_failures"]}
        assert acknowledged_id not in visible
        assert reviewed_only_id in visible
        with Session(engine) as session:
            for run_id in (acknowledged_id, reviewed_only_id):
                original = session.get(JobRun, run_id)
                assert original is not None
                assert original.status == "succeeded"
                assert original.result["overall"] == "FAIL"
    finally:
        cleanup(engine)


def test_overview_ops_module_hides_acknowledged_failed_run(engine, client, monkeypatch):
    monkeypatch.setattr("qp.api.overview._now", lambda: NOW)
    cleanup(engine)
    try:
        with Session(engine) as session:
            failed = JobRun(
                job_name="market.ingest_legacy",
                status="failed",
                trigger="timer",
                started_at=NOW - dt.timedelta(hours=2),
                finished_at=NOW - dt.timedelta(hours=2),
                result={},
                error="DataError: value too long for type character varying(64)",
            )
            session.add(failed)
            session.commit()
            failed_id = failed.id
        data = _get(client, engine, ["ops:read"])
        assert data["modules"]["ops"]["status"] == "failed"
        assert data["modules"]["ops"]["summary"] == "firing 告警 0；今日失败 1；阻断 0"
        assert [row["id"] for row in data["modules"]["ops"]["metrics"]["failed_jobs"]] == [failed_id]
        with Session(engine) as session:
            append_review(
                session,
                original_run_id=failed_id,
                reviewer="test",
                reason="pre-fix ingestion failure; later runs succeeded",
                fields={"same_day_failure": "acknowledged"},
                now=NOW,
            )
            session.commit()
        data = _get(client, engine, ["ops:read"])
        assert data["modules"]["ops"]["status"] == "ok"
        assert data["modules"]["ops"]["summary"] == "firing 告警 0；今日失败 0；阻断 0"
        assert data["modules"]["ops"]["metrics"]["failed_jobs"] == []
        with Session(engine) as session:
            original = session.get(JobRun, failed_id)
            assert original is not None
            assert original.status == "failed"
            assert original.error.startswith("DataError")
    finally:
        cleanup(engine)


def test_overview_same_day_failures_survive_newer_runs_after_holiday(engine, client, monkeypatch):
    """The business day can be an earlier open day (holiday/weekend).  Later
    runs must not push that day's recovered failure out of the same-day query.
    """
    business_day = dt.date(2026, 11, 20)  # Friday
    holiday = business_day + dt.timedelta(days=1)
    now = dt.datetime(2026, 11, 21, 10, 0, tzinfo=dt.timezone(dt.timedelta(hours=8)))
    monkeypatch.setattr("qp.api.overview._now", lambda: now)
    cleanup(engine)
    try:
        with Session(engine) as session:
            session.add(TradingDay(origin="qp", date=business_day, is_open=True, source="test"))
            session.add(TradingDay(origin="qp", date=holiday, is_open=False, source="test"))
            failed = JobRun(
                job_name="research.compare",
                status="failed",
                trigger="test",
                started_at=dt.datetime(2026, 11, 20, 9, 0, tzinfo=now.tzinfo),
                finished_at=dt.datetime(2026, 11, 20, 9, 0, tzinfo=now.tzinfo),
                result={"overall": "FAIL"},
            )
            session.add(failed)
            session.flush()
            recovered = JobRun(
                job_name="research.compare",
                status="succeeded",
                trigger="test",
                started_at=dt.datetime(2026, 11, 20, 10, 0, tzinfo=now.tzinfo),
                finished_at=dt.datetime(2026, 11, 20, 10, 0, tzinfo=now.tzinfo),
                result={"overall": "PASS"},
            )
            session.add(recovered)
            session.flush()
            # More later runs than the previous unfiltered newest-300 window, so a
            # day filter is required to keep the business day's failure visible.
            base = dt.datetime(2026, 11, 21, 0, 0, tzinfo=now.tzinfo)
            session.add_all(
                [
                    JobRun(
                        job_name="test.other.job",
                        status="succeeded",
                        trigger="test",
                        started_at=base + dt.timedelta(minutes=index),
                        finished_at=base + dt.timedelta(minutes=index),
                        result={},
                    )
                    for index in range(310)
                ]
            )
            session.commit()
            failed_id, recovered_id = failed.id, recovered.id
        assert not _get(client, engine, ["signals:read"])["same_day_failures"]
        data = _get(client, engine, ["research:read"])
        assert data["business_date"] == business_day.isoformat()
        matched = [item for item in data["same_day_failures"] if item["run_id"] == failed_id]
        assert matched, data["same_day_failures"]
        assert matched[0]["status"] == "failed"
        assert matched[0]["recovered_by_run_id"] == recovered_id
    finally:
        cleanup(engine)


def test_overview_keeps_posthoc_result_out_of_natural_count(engine):
    from qp.api.overview import _acceptance_result, _recent_quality

    cleanup(engine)
    try:
        seed(engine)
        with Session(engine) as session:
            run = session.scalars(select(JobRun).where(JobRun.job_name == "signals.acceptance")).one()
            formal_result = dict(run.result)
            run.trigger = "manual"
            row = _recent_quality(session, DAY, NOW)[-1]
            assert row["acceptance"] == "PASS" and row["run_quality"] == "reassessed" and not row["natural_pass"]
            run.trigger = "timer"
            run.result = {**run.result, "generated_at": (NOW + dt.timedelta(days=1)).isoformat()}
            assert _acceptance_result(run, DAY)["natural_pass"] is False
            # Keep a formal failure in the window even if a later manual run passes.
            run.result = {"date": DAY.isoformat(), "verdict": "FAIL", "run_quality": "failed", "natural_pass": False}
            review = _add_job(
                session,
                "signals.acceptance",
                {"date": DAY.isoformat(), "verdict": "PASS", "run_quality": "natural", "natural_pass": True},
            )
            review.trigger = "manual"
            review.started_at = NOW + dt.timedelta(minutes=1)
            sample = _recent_quality(session, DAY, NOW)[-1]
            assert sample["acceptance"] == "FAIL" and sample["run_quality"] == "failed" and not sample["natural_pass"]
            run.result = formal_result
            assert _recent_quality(session, DAY, NOW)[-1]["natural_pass"] is True
    finally:
        cleanup(engine)


@pytest.mark.parametrize("noise", [0, 501])
def test_recovered_failures_respect_scope_and_survive_same_day_traffic(engine, client, monkeypatch, noise):
    monkeypatch.setattr("qp.api.overview._now", lambda: NOW)
    cleanup(engine)
    try:
        with Session(engine) as session:
            session.add(TradingDay(origin="qp", date=DAY, is_open=True, source="test"))
            failed_id = _add_job(session, "market.health", {}, status="failed").id
            _add_job(session, "market.health", {"verdict": "FAIL"})
            recovered_id = _add_job(session, "market.health", {"checks": {"db": "ok"}}).id
            session.add_all(
                [
                    JobRun(
                        job_name="ops.unrelated",
                        status="succeeded",
                        trigger="timer",
                        started_at=NOW,
                        finished_at=NOW,
                        result={},
                    )
                    for _ in range(noise)
                ]
            )
            session.commit()
        assert _get(client, engine, ["research:read"])["same_day_failures"] == []
        for scope in ("market:read", "ops:read"):
            visible = _get(client, engine, [scope])["same_day_failures"]
            assert {item["run_id"]: item["recovered_by_run_id"] for item in visible}[failed_id] == recovered_id
        with Session(engine) as session:
            append_review(
                session,
                original_run_id=failed_id,
                reviewer="test",
                reason="seen",
                fields={"same_day_failure": "acknowledged"},
                now=NOW,
            )
            session.commit()
        assert all(item["run_id"] != failed_id for item in _get(client, engine, ["market:read"])["same_day_failures"])
        restricted = {"authorization": f"Bearer {_token(engine, ['research:read'])}"}
        for url in ("/api/market/health", "/api/ops/job-runs"):
            assert client.get(url, headers=restricted).status_code == 403
    finally:
        cleanup(engine)


def test_overview_query_count_does_not_grow_per_day_or_snapshot(engine, client, monkeypatch):
    from sqlalchemy import event
    from sqlalchemy.engine import Engine

    monkeypatch.setattr("qp.api.overview._now", lambda: NOW)
    cleanup(engine)
    try:
        seed(engine)
        token = _token(engine, ["signals:read", "research:read"])

        def measured():
            queries = []

            def count(conn, cursor, statement, *args):
                if statement.lstrip().upper().startswith("SELECT"):
                    queries.append(statement)

            event.listen(Engine, "before_cursor_execute", count)
            try:
                res = client.get("/api/overview", headers={"authorization": f"Bearer {token}"})
                assert res.status_code == 200
                return len(queries), res.json()["recent_quality"]
            finally:
                event.remove(Engine, "before_cursor_execute", count)

        before, one = measured()
        with Session(engine) as session:
            for i in range(1, 20):
                prior = DAY - dt.timedelta(days=i)
                session.add(TradingDay(origin="qp", date=prior, is_open=prior.weekday() < 5, source="test"))
                for h in (5, 20):
                    session.add(
                        EtfScoreRun(
                            model_version=f"past-{h}-{i}",
                            model_sha256="a" * 64,
                            data_cutoff=prior,
                            label_horizon=h,
                            metrics={},
                            notes="test",
                        )
                    )
                _add_job(session, "signals.test", {}, status="failed")
                _add_job(session, "signals.test", {})
            session.commit()
        after, ten = measured()
        assert len(ten) == 10 and ten[-1] == one[0]
        print(f"overview SELECTs: {before} -> {after}")
        assert 0 < after <= before + 1
    finally:
        cleanup(engine)


def test_evidence_is_bound_to_scope_job_and_snapshot(engine, client, monkeypatch):
    monkeypatch.setattr("qp.api.overview._now", lambda: NOW)
    cleanup(engine)
    try:
        seed(engine)
        market = {"authorization": f"Bearer {_token(engine, ['market:read'])}"}
        research = {"authorization": f"Bearer {_token(engine, ['research:read'])}"}
        card = client.get("/api/overview", headers=market).json()["modules"]["market"]
        job_id = card["evidence"]["job_run_id"]
        path = f"/api/overview/evidence/market/{job_id}"
        assert client.get(path, headers=research).status_code == 403
        assert client.get(f"/api/overview/evidence/research/{job_id}", headers=research).status_code == 404
        with Session(engine) as s:
            _add_job(s, "market.health", {"checks": {"db": "failed"}})
            job = _add_job(s, "research.compare", {"overall": "FAIL", "files": ["private"]})
            s.commit()
            compare_id = job.id
        assert client.get(path, headers=market).json()["checks"]["db"] == "ok"
        data = client.get(f"/api/overview/evidence/research/{compare_id}", headers=research).json()
        assert data["checks"] == {"overall": "FAIL"} and "private" not in str(data)
        path = "/api/research/etf-score"
        snapshot = client.get(f"{path}?horizon=5", headers=research).json()["run"]["id"]
        assert client.get(f"{path}?run_id={snapshot}&horizon=20", headers=research).json()["run"] is None
        assert client.get(f"{path}?run_id={snapshot}", headers=research).json()["run"]["label_horizon"] == 5
    finally:
        cleanup(engine)
