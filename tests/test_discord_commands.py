from __future__ import annotations

from types import SimpleNamespace

from reviewer_bot.assignments.service import AssignmentResult
from reviewer_bot.db.models import Assignment, GitHubItem, ItemEvaluation
from reviewer_bot.discord.commands import (
    _assignment_item_link,
    _assignment_thread_starter_content,
    _assignment_thread_title,
    _command_channel_limit_message,
    _create_assignment_embed,
    _format_assignment_rows,
    _is_allowed_command_channel,
    _linked_discord_assignment_rows,
    _suppress_embed_url,
    format_help_text,
)


def test_linked_discord_assignment_rows_require_discord_and_github_identity() -> None:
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
            github_login=None,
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

    linked = _linked_discord_assignment_rows(rows)

    assert len(linked) == 1
    assert linked[0].item_number == 1


def test_suppress_embed_url_wraps_link_in_angle_brackets() -> None:
    assert _suppress_embed_url("https://github.com/login/device") == (
        "<https://github.com/login/device>"
    )


def test_command_channel_gate_requires_configured_channel() -> None:
    assert _is_allowed_command_channel(SimpleNamespace(channel_id=123), 123)
    assert not _is_allowed_command_channel(SimpleNamespace(channel_id=456), 123)
    assert not _is_allowed_command_channel(SimpleNamespace(channel_id=123), None)


def test_command_channel_limit_message_points_to_configured_channel() -> None:
    assert _command_channel_limit_message(123) == "Bot commands are only available in <#123>."
    assert "DISCORD_CHANNEL_ID" in _command_channel_limit_message(None)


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

    assert _assignment_item_link(session, row) == "[#123](<https://github.com/owner/repo/pull/123>)"


def test_format_assignment_rows_groups_by_discord_user_without_ping_payload(session) -> None:
    rows = [
        Assignment(
            repo_full_name="owner/repo",
            item_number=123,
            item_type="issue",
            discord_user_id="10",
            discord_display_name="Alice",
            github_login="alice",
            source="github:alice",
        ),
        Assignment(
            repo_full_name="owner/repo",
            item_number=456,
            item_type="pr",
            discord_user_id="10",
            discord_display_name="Alice",
            github_login="alice",
            source="discord_manual",
        ),
    ]

    assert _format_assignment_rows(session, rows) == (
        "Reviewers are currently working on:\n"
        "<@10>: [#123](<https://github.com/owner/repo/issues/123>), "
        "[#456](<https://github.com/owner/repo/pull/456>)."
    )


def test_help_text_only_lists_enabled_commands() -> None:
    text = format_help_text({"assign", "review-report", "assignments", "help"})

    assert "`/assign item:<issue-or-pr>`" in text
    assert "`/review-report`" in text
    assert "`/assignments`" in text
    assert "`/assignments [format]`" not in text
    assert "`/help`" in text
    assert "`/ask question:<text>`" not in text
    assert "`/link-github`" not in text


def test_assign_help_documents_supported_item_forms() -> None:
    text = format_help_text({"assign"})

    assert "`item`: GitHub issue/PR URL, `#<number>`, or `<number>`." in text
    assert "/assign item:https://github.com/huggingface/lerobot/pull/3610" in text
    assert "/assign item:#3610" in text
    assert "/assign item:3610" in text


def test_assignment_thread_content_uses_linked_github_identity_without_raw_urls() -> None:
    result = AssignmentResult(
        repo_full_name="owner/repo",
        item_number=123,
        item_type="pr",
        github_login="alice",
        url="https://github.com/owner/repo/pull/123",
        title="Fix bug",
    )
    interaction = SimpleNamespace(user=SimpleNamespace(mention="<@10>"))

    assert _assignment_thread_title(result) == "PR #123"
    assert _assignment_thread_starter_content(interaction, result) == (
        "<@10> [alice](<https://github.com/alice>) is handling "
        "[PR #123](<https://github.com/owner/repo/pull/123>)"
    )


def test_create_assignment_embed_reuses_report_item_card_format(session) -> None:
    session.add(
        GitHubItem(
            repo_full_name="owner/repo",
            number=123,
            type="issue",
            url="https://github.com/owner/repo/issues/123",
            title="Dataset loading regression",
            body_excerpt="Fallback body",
            state="open",
        )
    )
    session.add(
        ItemEvaluation(
            repo_full_name="owner/repo",
            item_number=123,
            item_type="issue",
            status="completed",
            section="Priority Bugs",
            summary="LLM summary",
        )
    )
    session.commit()
    result = AssignmentResult(
        repo_full_name="owner/repo",
        item_number=123,
        item_type="issue",
        github_login="alice",
        url="https://github.com/owner/repo/issues/123",
        title="Fallback title",
    )

    embed = _create_assignment_embed(session, result)

    assert embed.title == "Issue #123 · Dataset loading regression"
    assert embed.url == "https://github.com/owner/repo/issues/123"
    assert embed.description == "LLM summary"
