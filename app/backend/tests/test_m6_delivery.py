"""M6.5 shadow delivery."""

from __future__ import annotations

import datetime as dt

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from qp.jobs.registry import JobContext
from qp.models.notify import Outbox
from qp.models.reports import Report, ReportDelivery, ReportReceipt, ReportSource
from qp.reports.archive import freeze_report
from qp.reports.delivery import shadow_deliver

DAY = dt.date(2026, 11, 12)


def cleanup(engine) -> None:
    with Session(engine) as session:
        for model in (ReportReceipt, ReportDelivery, ReportSource, Report):
            session.execute(delete(model))
        session.execute(delete(Outbox))
        session.commit()


def count(engine, model) -> int:
    with Session(engine) as session:
        return session.scalar(select(func.count()).select_from(model)) or 0


def test_shadow_delivery_is_idempotent_and_never_sends(engine):
    cleanup(engine)
    try:
        with Session(engine) as session:
            report, _ = freeze_report(
                session, kind="daily_research_summary", business_date=DAY, payload={"text": "hello"}
            )
            delivery, outbox = shadow_deliver(session, report)
            session.commit()
            assert delivery.mode == "shadow" and delivery.status == "shadowed"
            assert delivery.sent_at is not None
            assert delivery.send_result["note"].startswith("shadow mode")
            assert outbox is not None and outbox.mode == "shadow" and outbox.status == "pending"

            assert outbox.body == "hello"
            again, _ = shadow_deliver(session, report)
            session.commit()
            assert again.id == delivery.id
        assert count(engine, ReportDelivery) == 1
        assert count(engine, Outbox) == 1
    finally:
        cleanup(engine)


def test_shadow_deliver_job_covers_the_day(engine, monkeypatch):
    cleanup(engine)
    try:
        with Session(engine) as session:
            for kind in ("daily_research_summary", "research_digest"):
                freeze_report(session, kind=kind, business_date=DAY, payload={"text": kind})
            session.commit()
        monkeypatch.setenv("QP_REPORT_DATE", DAY.isoformat())
        from qp.jobs.reports import shadow_deliver_job

        result = shadow_deliver_job(JobContext(engine=engine, run_id=0, name="reports.shadow_deliver"))
        assert result["reports"] == 2
        assert count(engine, ReportDelivery) == 2
        assert count(engine, Outbox) == 2
    finally:
        cleanup(engine)
