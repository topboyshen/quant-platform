"""Record the return convention on outcome rows without rewriting historical values.

Revision ID: 0021
Revises: 0020
"""

import sqlalchemy as sa
from alembic import op

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None

_LEGACY = "legacy_deployed_gross_benchmark_v0"


def upgrade() -> None:
    # Existing rows were produced by the legacy convention (net return on deployed
    # cash, gross benchmark return).  They are marked, not recalculated or rewritten.
    for table in (
        "decision_outcome",
        "shadow_outcome",
        "rule_shadow_outcome",
        "chain_outcome",
    ):
        # Adding a constant server default populates existing rows as part of the
        # DDL without firing row-level UPDATE triggers (chain_outcome is append-only)
        # and without rewriting any numeric value.  Drop the default immediately so
        # only the migration backfill uses it; application writes set the convention
        # explicitly.
        op.add_column(
            table,
            sa.Column("return_convention", sa.Text(), nullable=True, server_default=_LEGACY),
            schema="signals",
        )
        op.alter_column(table, "return_convention", schema="signals", server_default=None)


def downgrade() -> None:
    for table in (
        "chain_outcome",
        "rule_shadow_outcome",
        "shadow_outcome",
        "decision_outcome",
    ):
        op.drop_column(table, "return_convention", schema="signals")
