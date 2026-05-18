from __future__ import annotations

from reviewer_bot.config import Settings


def test_device_flow_is_default() -> None:
    settings = Settings(_env_file=None)
    assert settings.github_oauth_flow == "device"


def test_default_enabled_discord_commands_are_public_commands_only() -> None:
    settings = Settings(_env_file=None)
    assert settings.enabled_discord_commands == {"assign", "review-report", "assignments"}


def test_enabled_discord_commands_support_all_and_ignore_unknowns() -> None:
    all_settings = Settings(_env_file=None, discord_enabled_commands="all")
    assert "link-github" in all_settings.enabled_discord_commands
    assert "ask" in all_settings.enabled_discord_commands

    typo_settings = Settings(_env_file=None, discord_enabled_commands="assign,unknown")
    assert typo_settings.enabled_discord_commands == {"assign"}
    assert typo_settings.unknown_discord_commands == {"unknown"}
