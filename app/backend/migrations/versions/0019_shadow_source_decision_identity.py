"""Retain each scheduled attempt's shadow sample and its original outcomes.

Revision ID: 0019
Revises: 0018
"""

import sqlalchemy as sa
from alembic import op

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None

OLD_KEY = "uq_shadow_signal_decision_date_code"


def upgrade() -> None:
    # The unique source_decision_id from 0012 still makes replay idempotent.
    op.drop_constraint(OLD_KEY, "shadow_signal", schema="signals", type_="unique")


def downgrade() -> None:
    # Refuse the downgrade before deleting or merging any audit evidence.
    op.execute("LOCK TABLE signals.shadow_signal IN ACCESS EXCLUSIVE MODE")
    duplicate = op.get_bind().scalar(
        sa.text("SELECT 1 FROM signals.shadow_signal GROUP BY decision_date, code HAVING count(*) > 1 LIMIT 1")
    )
    if duplicate:
        raise RuntimeError("Cannot restore date/code uniqueness without losing shadow attempt history")
    op.create_unique_constraint(OLD_KEY, "shadow_signal", ["decision_date", "code"], schema="signals")
