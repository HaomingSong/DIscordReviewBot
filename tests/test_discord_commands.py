from __future__ import annotations

from reviewer_bot.db.models import Assignment
from reviewer_bot.discord.commands import (
    DISCORD_CONTENT_LIMIT,
    _assignment_attachment_summary,
)


def test_assignment_attachment_summary_counts_items_and_owners() -> None:
    rows = [
        Assignment(
            repo_full_name="owner/repo",
            item_number=1,
            item_type="issue",
            discord_user_id="10",
            discord_display_name="Alice",
            github_login="alice",
            source="github:alice",
        ),
        Assignment(
            repo_full_name="owner/repo",
            item_number=2,
            item_type="pr",
            discord_user_id="10",
            discord_display_name="Alice",
            github_login="alice",
            source="github:alice",
        ),
        Assignment(
            repo_full_name="owner/repo",
            item_number=3,
            item_type="issue",
            discord_user_id=None,
            discord_display_name="",
            github_login="bob",
            source="github:bob",
        ),
    ]

    summary = _assignment_attachment_summary(rows, selected_format="compact")

    assert "3 item(s)" in summary
    assert "2 reviewer(s)" in summary
    assert str(DISCORD_CONTENT_LIMIT) in summary
