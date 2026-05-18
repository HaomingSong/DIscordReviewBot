from __future__ import annotations

import json
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from reviewer_bot.assignments.detector import detect_soft_claim
from reviewer_bot.assignments.service import AssignmentService
from reviewer_bot.db.models import DiscordMessage, User
from reviewer_bot.github.parsing import extract_item_refs


def index_message(
    session: Session,
    *,
    message_id: str,
    guild_id: str | None,
    channel_id: str,
    author_id: str,
    author_display_name: str,
    content: str,
    created_at: datetime,
) -> DiscordMessage:
    refs = extract_item_refs(content)
    existing = session.scalar(select(DiscordMessage).where(DiscordMessage.message_id == message_id))
    if existing is None:
        existing = DiscordMessage(
            message_id=message_id,
            guild_id=guild_id,
            channel_id=channel_id,
            author_id=author_id,
            created_at_discord=created_at,
        )
    existing.author_display_name = author_display_name
    existing.content = content
    existing.referenced_items_json = json.dumps([ref.__dict__ for ref in refs])
    session.add(existing)
    session.commit()
    return existing


def maybe_create_soft_claims(
    session: Session,
    *,
    assignment_service: AssignmentService,
    content: str,
    author_id: str,
    author_display_name: str,
    default_repo: str | None,
) -> int:
    detection = detect_soft_claim(content)
    if detection is None:
        return 0
    user = session.scalar(select(User).where(User.discord_user_id == author_id))
    github_login = user.github_login if user else None
    created = 0
    for ref in detection.refs:
        repo = ref.repo_full_name or default_repo
        if not repo:
            continue
        assignment_service.create_soft_claim(
            session,
            repo_full_name=repo,
            item_number=ref.number,
            item_type=ref.item_type or "issue",
            discord_user_id=author_id,
            discord_display_name=author_display_name,
            github_login=github_login,
        )
        created += 1
    return created


def normalize_discord_dt(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)
