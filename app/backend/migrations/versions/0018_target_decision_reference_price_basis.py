"""Store the observed price basis of the EOD decision's reference close.

Revision ID: 0018
Revises: 0017
"""

import sqlalchemy as sa
from alembic import op

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "target_decision",
        sa.Column("reference_price_basis", sa.String(length=16), nullable=True),
        schema="signals",
    )


def downgrade() -> None:
    op.drop_column("target_decision", "reference_price_basis", schema="signals")
