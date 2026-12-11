"""Keep indeterminate shadow executions without recording returns.

Revision ID: 0020
Revises: 0019
"""

import sqlalchemy as sa
from alembic import op

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None

_NAME = "ck_shadow_outcome_fill_status"
_OLD = "fill_status IN ('filled','unfilled')"


def _replace(condition: str) -> None:
    op.drop_constraint(op.f(_NAME), "shadow_outcome", schema="signals", type_="check")
    op.create_check_constraint(op.f(_NAME), "shadow_outcome", condition, schema="signals")


def upgrade() -> None:
    _replace(
        # Spell out whitespace: PostgreSQL's [:space:] depends on the database locale.
        _OLD + " OR (fill_status = 'uncertain' AND COALESCE(fill_reason, '') ~ "
        r"U&'[^\0009-\000d\001c-\0020\0085\00a0\1680\2000-\200a\2028\2029\202f\205f\3000]'"
        " AND gross_return IS NULL AND net_return IS NULL"
        " AND benchmark_return IS NULL AND excess_return IS NULL)"
    )


def downgrade() -> None:
    # A concurrent insert cannot invalidate the check after it has passed.
    op.execute("LOCK TABLE signals.shadow_outcome IN ACCESS EXCLUSIVE MODE")
    if op.get_bind().scalar(sa.text("SELECT 1 FROM signals.shadow_outcome WHERE fill_status='uncertain' LIMIT 1")):
        raise RuntimeError("Cannot restore the previous constraint without losing uncertain shadow outcomes")
    _replace(_OLD)
