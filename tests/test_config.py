from __future__ import annotations

from reviewer_bot.config import Settings


def test_device_flow_is_default() -> None:
    settings = Settings()
    assert settings.github_oauth_flow == "device"
