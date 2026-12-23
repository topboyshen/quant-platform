"""Verify that retirement is scoped to the old research mirror and its reports."""

import datetime as dt

from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import inspect, select
from sqlalchemy.orm import Session

from qp.cli import _alembic_cfg
from qp.models.notify import Outbox
from qp.models.ops import JobDef
from qp.models.reports import Report, ReportSource
from qp.reports.archive import freeze_report
from qp.reports.delivery import shadow_deliver


def test_retirement_removes_only_profit_mirror_and_dedicated_reports(engine):
    scripts = ScriptDirectory.from_config(_alembic_cfg())
    migration = scripts.get_revision("0022").module
    mirror = {"profit_run", "profit_pick", "profit_observation", "profit_run_attempt"}
    day = dt.date(2098, 1, 7)
    with engine.connect() as conn, conn.begin() as transaction:
        assert mirror.isdisjoint(inspect(conn).get_table_names(schema="research"))
        with Operations.context(MigrationContext.configure(conn, opts={"script": scripts})):
            migration.downgrade()
            assert mirror <= set(inspect(conn).get_table_names(schema="research"))
            with Session(conn) as session:
                session.add_all([JobDef(name="research.import_profit"), JobDef(name="test.research.keep")])
                for kind in ("profit_summary", "profit_radar_health", "daily_research_summary"):
                    report, _ = freeze_report(session, kind=kind, business_date=day, payload={"text": kind})
                    session.add(ReportSource(report_id=report.id, source="retirement_test"))
                    shadow_deliver(session, report)
                session.commit()
            migration.upgrade()
        assert mirror.isdisjoint(inspect(conn).get_table_names(schema="research"))
        with Session(conn) as session:
            assert session.get(JobDef, "research.import_profit") is None
            assert session.get(JobDef, "test.research.keep") is not None
            assert session.scalars(select(Report.kind).where(Report.business_date == day)).all() == [
                "daily_research_summary"
            ]
            assert len(session.scalars(select(ReportSource).where(ReportSource.source == "retirement_test")).all()) == 1
            assert session.scalars(
                select(Outbox.dedup_key).where(Outbox.dedup_key.contains(day.isoformat()))
            ).all() == [f"report:daily_research_summary:{day}:v1"]
        transaction.rollback()
