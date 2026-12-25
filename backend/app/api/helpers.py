from __future__ import annotations

from collections.abc import Collection as AbstractCollection, Sequence
from datetime import datetime
from typing import Any, Optional

from fastapi import HTTPException, status
from pydantic import BaseModel
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from app.core.emoji_moderation import reset_moderation_on_edit
from app.models import EmojiComment, EmojiLike, EmojiReport, EmojiSubmission, User
from app.schemas import Emoji, EmojiReportItem, EmojiUpdate


def commit_emoji_change(session: Session) -> None:
    """Commit an emoji mutation and normalize unique-key races to HTTP 400."""
    try:
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Emoji already exists",
        ) from exc


def provided_changes(
    payload: BaseModel, *, nullable: AbstractCollection[str]
) -> dict[str, Any]:
    """Return only the fields the client actually sent.

    An explicit null clears a field listed in ``nullable``. For any other field
    the column is required, so null means "no change", same as omitting it.
    """
    return {
        name: value
        for name, value in payload.model_dump(exclude_unset=True).items()
        if value is not None or name in nullable
    }


def apply_emoji_update(submission: EmojiSubmission, payload: EmojiUpdate) -> None:
    """Copy an edit onto a submission, sending approved entries back to review."""
    changes = provided_changes(payload, nullable={"description", "category"})
    reset_moderation_on_edit(submission, changes)
    if "keywords" in changes:
        submission.keyword_list = normalize_keywords(changes.pop("keywords"))
    for name, value in changes.items():
        setattr(submission, name, value)


def normalize_keywords(keywords: list[str]) -> list[str]:
    return sorted({tag.strip() for tag in keywords if tag.strip()})


def load_like_counts(
    session: Session,
    emoji_ids: list[int],
    *,
    since: Optional[datetime] = None,
) -> dict[int, int]:
    if not emoji_ids:
        return {}

    query = (
        select(EmojiLike.emoji_id, func.count().label("cnt"))
        .where(EmojiLike.emoji_id.in_(emoji_ids))
        .group_by(EmojiLike.emoji_id)
    )
    if since is not None:
        query = query.where(EmojiLike.created_at >= since)
    rows = session.exec(query).all()
    return {row[0]: row[1] for row in rows}


def load_comment_counts(session: Session, emoji_ids: list[int]) -> dict[int, int]:
    if not emoji_ids:
        return {}

    rows = session.exec(
        select(EmojiComment.emoji_id, func.count().label("cnt"))
        .where(
            EmojiComment.emoji_id.in_(emoji_ids),
            EmojiComment.deleted_at.is_(None),
        )
        .group_by(EmojiComment.emoji_id)
    ).all()
    return {row[0]: row[1] for row in rows}


def load_submitter_names(session: Session, submissions: Sequence[EmojiSubmission]) -> dict[int, str | None]:
    submitter_ids = {submission.submitter_id for submission in submissions if submission.submitter_id}
    if not submitter_ids:
        return {}

    rows = session.exec(select(User.id, User.display_name).where(col(User.id).in_(submitter_ids))).all()
    return {row[0]: row[1] for row in rows}


def load_liked_set(session: Session, current_user: Optional[User], emoji_ids: list[int]) -> set[int]:
    if current_user is None or not emoji_ids:
        return set()

    rows = session.exec(
        select(EmojiLike.emoji_id).where(
            EmojiLike.user_id == current_user.id,
            EmojiLike.emoji_id.in_(emoji_ids),
        )
    ).all()
    return set(rows)


def can_manage_submission(submission: EmojiSubmission, current_user: Optional[User]) -> bool:
    # Never fall back to submitter_email: registration doesn't verify addresses, so
    # anyone could claim an ownerless submission by signing up with its email.
    return current_user is not None and submission.submitter_id == current_user.id


def build_emoji_items(
    session: Session,
    submissions: Sequence[EmojiSubmission],
    *,
    current_user: Optional[User],
    like_counts: Optional[dict[int, int]] = None,
) -> list[Emoji]:
    """Shape submissions for the API, batch-loading all related data.

    Every endpoint returning an ``Emoji`` goes through here so a response can't
    silently fall back to schema defaults such as ``like_count=0``. Pass
    ``like_counts`` when the caller's query already computed them.
    """
    emoji_ids = [submission.id for submission in submissions if submission.id is not None]
    if like_counts is None:
        like_counts = load_like_counts(session, emoji_ids)
    comment_counts = load_comment_counts(session, emoji_ids)
    liked_set = load_liked_set(session, current_user, emoji_ids)
    submitter_names = load_submitter_names(session, submissions)

    return [
        Emoji(
            id=submission.id or 0,
            symbol=submission.symbol,
            title=submission.title,
            description=submission.description,
            category=submission.category,
            keywords=submission.keyword_list,
            can_delete=can_manage_submission(submission, current_user),
            like_count=like_counts.get(submission.id or 0, 0),
            comment_count=comment_counts.get(submission.id or 0, 0),
            is_liked=submission.id in liked_set,
            created_at=submission.created_at,
            submitter_id=submission.submitter_id,
            submitter_name=submitter_names.get(submission.submitter_id or 0),
            moderation_status=submission.moderation_status,  # type: ignore[arg-type]
            moderation_reason=submission.moderation_reason,
        )
        for submission in submissions
    ]


def build_emoji_item(
    session: Session, submission: EmojiSubmission, *, current_user: Optional[User]
) -> Emoji:
    return build_emoji_items(session, [submission], current_user=current_user)[0]


def build_report_item(
    report: EmojiReport,
    *,
    emoji: EmojiSubmission,
    reporter: User,
    resolved_by: Optional[User],
) -> EmojiReportItem:
    return EmojiReportItem(
        id=report.id or 0,
        emoji_id=report.emoji_id,
        emoji_symbol=emoji.symbol,
        emoji_title=emoji.title,
        reporter_id=report.reporter_id,
        reporter_name=reporter.display_name,
        reporter_email=reporter.email,
        reason=report.reason,  # type: ignore[arg-type]
        details=report.details,
        status=report.status,  # type: ignore[arg-type]
        admin_note=report.admin_note,
        created_at=report.created_at,
        updated_at=report.updated_at,
        resolved_at=report.resolved_at,
        resolved_by_id=report.resolved_by_id,
        resolved_by_name=resolved_by.display_name if resolved_by is not None else None,
    )


__all__ = [
    "apply_emoji_update",
    "build_emoji_item",
    "build_emoji_items",
    "build_report_item",
    "can_manage_submission",
    "commit_emoji_change",
    "load_comment_counts",
    "load_like_counts",
    "load_liked_set",
    "load_submitter_names",
    "normalize_keywords",
    "provided_changes",
]
