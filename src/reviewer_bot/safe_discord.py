from __future__ import annotations

from typing import Any

import discord


def force_no_mentions(kwargs: dict[str, Any]) -> dict[str, Any]:
    kwargs["allowed_mentions"] = discord.AllowedMentions.none()
    return kwargs


async def safe_channel_send(channel: discord.abc.Messageable, **kwargs: Any) -> Any:
    return await channel.send(**force_no_mentions(kwargs))


async def safe_interaction_reply(
    interaction: discord.Interaction,
    *,
    ephemeral: bool = False,
    **kwargs: Any,
) -> Any:
    kwargs = force_no_mentions(kwargs)
    kwargs["ephemeral"] = ephemeral
    if interaction.response.is_done():
        return await interaction.followup.send(**kwargs)
    return await interaction.response.send_message(**kwargs)


async def safe_interaction_followup(
    interaction: discord.Interaction,
    *,
    ephemeral: bool = False,
    **kwargs: Any,
) -> Any:
    kwargs = force_no_mentions(kwargs)
    kwargs["ephemeral"] = ephemeral
    return await interaction.followup.send(**kwargs)


async def safe_edit_original(interaction: discord.Interaction, **kwargs: Any) -> Any:
    return await interaction.edit_original_response(**force_no_mentions(kwargs))


async def safe_interaction_edit_message(interaction: discord.Interaction, **kwargs: Any) -> Any:
    return await interaction.response.edit_message(**force_no_mentions(kwargs))
