"""assign ownerless emoji submissions to the account that submitted them

Submissions created before submitter_id existed are identified only by email. The
app used to grant ownership on that email alone, but registration doesn't verify
addresses, so anyone could claim an entry by signing up with its email.

This records the owner once, and only with evidence beyond a matching address: the
email was verified through Google, or the account already existed when the emoji was
submitted. Anything else stays ownerless and is logged for manual review.

Data-only and not automatically reversible: back up the database first.

Revision ID: 20261225_0001
Revises: 20260711_0001
Create Date: 2026-12-25 00:00:00.000000
"""
from __future__ import annotations

import logging

from alembic import op
import sqlalchemy as sa


revision = "20261225_0001"
down_revision = "20260711_0001"
branch_labels = None
depends_on = None

logger = logging.getLogger("alembic.runtime.migration")

emoji = sa.table(
    "emojisubmission",
    sa.column("id", sa.Integer),
    sa.column("submitter_email", sa.String),
    sa.column("submitter_id", sa.Integer),
    sa.column("created_at", sa.DateTime),
)
user = sa.table(
    "user",
    sa.column("id", sa.Integer),
    sa.column("email", sa.String),
    sa.column("email_verified", sa.Boolean),
    sa.column("created_at", sa.DateTime),
)


def upgrade() -> None:
    bind = op.get_bind()
    # user.email is unique, so this matches at most one account per submission.
    proven_owner = (
        sa.select(user.c.id)
        .where(
            user.c.email == emoji.c.submitter_email,
            sa.or_(
                user.c.email_verified.is_(sa.true()),
                user.c.created_at <= emoji.c.created_at,
            ),
        )
        .correlate(emoji)
        .scalar_subquery()
    )
    result = bind.execute(
        sa.update(emoji)
        .where(emoji.c.submitter_id.is_(None), proven_owner.is_not(None))
        .values(submitter_id=proven_owner)
    )
    logger.info("Assigned an owner to %d legacy emoji submission(s)", result.rowcount)

    unresolved = bind.execute(
        sa.select(emoji.c.id).where(emoji.c.submitter_id.is_(None)).order_by(emoji.c.id)
    ).scalars().all()
    if unresolved:
        logger.warning(
            "%d emoji submission(s) have no provable owner and can no longer be edited by "
            "their submitter; review manually: ids=%s",
            len(unresolved),
            unresolved,
        )


def downgrade() -> None:
    # Backfilled rows can't be told apart from rows that always had an owner, and
    # older code handles a populated submitter_id correctly, so leave the data.
    pass
