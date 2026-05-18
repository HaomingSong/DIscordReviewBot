from __future__ import annotations

from reviewer_bot.db.models import Assignment
from reviewer_bot.discord.commands import (
    DISCORD_CONTENT_LIMIT,
    _assignment_attachment_summary,
    _assignment_item_link,
    _suppress_embed_url,
    format_help_text,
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


def test_suppress_embed_url_wraps_link_in_angle_brackets() -> None:
    assert _suppress_embed_url("https://github.com/login/device") == (
        "<https://github.com/login/device>"
    )


def test_assignment_item_link_uses_suppressed_raw_url(session) -> None:
    row = Assignment(
        repo_full_name="owner/repo",
        item_number=123,
        item_type="pr",
        discord_user_id="10",
        discord_display_name="Alice",
        github_login="alice",
        source="discord_manual",
    )

    assert _assignment_item_link(session, row) == "#123 <https://github.com/owner/repo/pull/123>"


def test_help_text_only_lists_enabled_commands() -> None:
    text = format_help_text({"assign", "review-report", "assignments", "help"})

    assert "`/assign item:<issue-or-pr>`" in text
    assert "`/review-report`" in text
    assert "`/assignments [format]`" in text
    assert "`/help`" in text
    assert "`/ask question:<text>`" not in text
    assert "`/link-github`" not in text


def test_assign_help_documents_supported_item_forms() -> None:
    text = format_help_text({"assign"})

    assert "`item`: GitHub issue/PR URL, `#<number>`, or `<number>`." in text
    assert "/assign item:https://github.com/huggingface/lerobot/pull/3610" in text
    assert "/assign item:#3610" in text
    assert "/assign item:3610" in text
