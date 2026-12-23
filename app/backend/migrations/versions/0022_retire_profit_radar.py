"""Retire Profit Radar and its two dedicated report types.

Revision ID: 0022
Revises: 0021

Only the local mirror belongs to this database. Historical job and import
receipts remain in the shared audit trail. Downgrade recreates empty tables.
"""

from alembic import op

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for table in ("profit_run_attempt", "profit_observation", "profit_pick", "profit_run"):
        op.drop_table(table, schema="research")

    # The shadow outbox has no report FK. Match its exact versioned identity.
    op.execute("""
        DELETE FROM notify.outbox AS o USING reports.report AS r
        WHERE r.kind IN ('profit_summary', 'profit_radar_health')
          AND o.mode = 'shadow'
          AND o.dedup_key = concat('report:', r.kind, ':', to_char(r.business_date, 'YYYY-MM-DD'), ':', 'v', r.version)
    """)
    # Report sources, deliveries and receipts follow their report via the 0010 FKs.
    op.execute("DELETE FROM reports.report WHERE kind IN ('profit_summary', 'profit_radar_health')")
    op.execute("""
        DELETE FROM ops.job_def WHERE name IN (
            'research.import_profit', 'reports.import_profit_summary',
            'reports.import_health_summary', 'reports.import_receipts'
        )
    """)


def downgrade() -> None:
    # 0008 contains only the four mirror tables and their indexes. An older
    # application's sync_job_defs recreates its own job definitions.
    op.get_context().script.get_revision("0008").module.upgrade()
