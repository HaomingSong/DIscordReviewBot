from __future__ import annotations

from unittest.mock import Mock

from reviewer_bot.bot import ReviewerBot, ReviewerServices
from reviewer_bot.config import Settings


def make_services(*, enabled_commands: str | None = None) -> ReviewerServices:
    settings_kwargs = {}
    if enabled_commands is not None:
        settings_kwargs["discord_enabled_commands"] = enabled_commands
    return ReviewerServices(
        settings=Settings(_env_file=None, **settings_kwargs),
        session_factory=Mock(),
        github=Mock(),
        github_sync=Mock(),
        oauth=Mock(),
        llm=Mock(),
        assignments=Mock(),
        reports=Mock(),
        evaluations=Mock(),
        ask=Mock(),
    )


def test_message_content_intent_is_enabled() -> None:
    bot = ReviewerBot(services=make_services())
    assert bot.intents.message_content is True


def test_default_command_exposure_is_public_commands_only() -> None:
    bot = ReviewerBot(services=make_services())
    names = {command.name for command in bot.tree.get_commands()}
    assert names == {"assign", "review-report", "assignments"}


def test_command_exposure_can_enable_all_commands() -> None:
    bot = ReviewerBot(services=make_services(enabled_commands="all"))
    names = {command.name for command in bot.tree.get_commands()}
    assert {"link-github", "assign", "review-report", "assignments", "ask", "help"} <= names
