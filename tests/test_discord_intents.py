from __future__ import annotations

from unittest.mock import Mock

from reviewer_bot.bot import ReviewerBot, ReviewerServices
from reviewer_bot.config import Settings


def make_services() -> ReviewerServices:
    return ReviewerServices(
        settings=Settings(_env_file=None),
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
