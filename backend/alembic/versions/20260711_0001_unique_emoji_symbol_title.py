"""enforce unique emoji symbol and title pairs

Revision ID: 20260711_0001
Revises: 20260513_0001
Create Date: 2026-07-11 00:00:00.000000
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "20260711_0001"
down_revision = "20260513_0001"
branch_labels = None
depends_on = None

CONSTRAINT_NAME = "uq_emojisubmission_symbol_title"


def _constraint_exists(inspector: sa.Inspector) -> bool:
    return any(
        set(constraint.get("column_names") or []) == {"symbol", "title"}
        for constraint in inspector.get_unique_constraints("emojisubmission")
    )


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if _constraint_exists(inspector):
        return

    duplicates = bind.execute(
        sa.text(
            "SELECT symbol, title, GROUP_CONCAT(id) AS ids "
            "FROM emojisubmission "
            "GROUP BY symbol, title HAVING COUNT(*) > 1 "
            "ORDER BY symbol, title"
        )
    ).mappings().all()
    if duplicates:
        details = "; ".join(
            f"({row['symbol']!r}, {row['title']!r}) ids=[{row['ids']}]"
            for row in duplicates
        )
        raise RuntimeError(
            "Cannot add unique emoji constraint because duplicate (symbol, title) "
            f"pairs exist: {details}. Resolve them manually and rerun the migration."
        )

    with op.batch_alter_table("emojisubmission") as batch_op:
        batch_op.create_unique_constraint(
            CONSTRAINT_NAME,
            ["symbol", "title"],
        )


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if not _constraint_exists(inspector):
        return
    with op.batch_alter_table("emojisubmission") as batch_op:
        batch_op.drop_constraint(CONSTRAINT_NAME, type_="unique")
