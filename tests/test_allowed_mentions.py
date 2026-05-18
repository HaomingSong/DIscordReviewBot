from __future__ import annotations

import discord

from reviewer_bot.safe_discord import force_no_mentions, safe_channel_send


class FakeChannel:
    def __init__(self) -> None:
        self.kwargs = None

    async def send(self, **kwargs):
        self.kwargs = kwargs
        return object()


def test_force_no_mentions_overrides_mentions() -> None:
    kwargs = force_no_mentions(
        {"content": "@everyone", "allowed_mentions": discord.AllowedMentions.all()}
    )
    assert kwargs["allowed_mentions"].everyone is False
    assert kwargs["allowed_mentions"].users is False
    assert kwargs["allowed_mentions"].roles is False


async def test_safe_channel_send_injects_no_mentions() -> None:
    channel = FakeChannel()
    await safe_channel_send(channel, content="@user")
    assert channel.kwargs is not None
    assert channel.kwargs["allowed_mentions"].users is False
