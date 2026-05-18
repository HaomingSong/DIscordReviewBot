from __future__ import annotations

import logging
from functools import wraps
from pathlib import Path

import discord
from discord import app_commands
from sqlalchemy import select

from reviewer_bot.assignments.service import AssignmentError, AssignmentResult, UserNotLinked
from reviewer_bot.db.models import Assignment, GitHubItem, ItemEvaluation
from reviewer_bot.discord.views import ReportSectionView
from reviewer_bot.llm.schemas import ReportItemOutput
from reviewer_bot.reports.renderer import create_report_item_embed, create_summary_embed
from reviewer_bot.safe_discord import (
    safe_channel_send,
    safe_interaction_followup,
    safe_interaction_reply,
)

logger = logging.getLogger(__name__)
DISCORD_MESSAGE_LIMIT = 2000


def register_commands(bot) -> None:
    tree = bot.tree
    services = bot.services
    enabled_commands = services.settings.enabled_discord_commands
    unknown_commands = services.settings.unknown_discord_commands
    if unknown_commands:
        logger.warning(
            "Ignoring unknown DISCORD_ENABLED_COMMANDS entries: %s",
            ", ".join(sorted(unknown_commands)),
        )
    logger.info("Registering Discord slash commands: %s", ", ".join(sorted(enabled_commands)))

    def exposed_command(name: str, **kwargs):
        def decorator(func):
            if name not in enabled_commands:
                logger.info("Discord slash command /%s disabled by DISCORD_ENABLED_COMMANDS", name)
                return func

            @wraps(func)
            async def channel_limited_command(
                interaction: discord.Interaction, *args, **command_kwargs
            ):
                if not _is_allowed_command_channel(
                    interaction, services.settings.discord_channel_id
                ):
                    logger.info(
                        "Rejected /%s outside configured channel user_id=%s channel_id=%s "
                        "allowed_channel_id=%s",
                        name,
                        interaction.user.id,
                        interaction.channel_id,
                        services.settings.discord_channel_id,
                    )
                    await safe_interaction_reply(
                        interaction,
                        ephemeral=True,
                        content=_command_channel_limit_message(
                            services.settings.discord_channel_id
                        ),
                    )
                    return None
                return await func(interaction, *args, **command_kwargs)

            return tree.command(name=name, **kwargs)(channel_limited_command)

        return decorator

    @exposed_command(
        name="link-github",
        description="Link your Discord account to GitHub using Device Flow.",
    )
    async def link_github(interaction: discord.Interaction) -> None:
        logger.info("Handling /link-github user_id=%s", interaction.user.id)
        if services.settings.github_oauth_flow == "callback":
            with services.session_factory() as session:
                url = services.oauth.create_authorization_url(
                    session,
                    discord_user_id=str(interaction.user.id),
                    discord_display_name=interaction.user.display_name,
                    guild_id=str(interaction.guild_id) if interaction.guild_id else None,
                    channel_id=str(interaction.channel_id) if interaction.channel_id else None,
                )
            await safe_interaction_reply(
                interaction,
                ephemeral=True,
                content=(
                    "Open this GitHub OAuth link to verify your account:\n"
                    f"{_suppress_embed_url(url)}"
                ),
            )
            return

        with services.session_factory() as session:
            device = await services.oauth.start_device_flow(
                session,
                discord_user_id=str(interaction.user.id),
                discord_display_name=interaction.user.display_name,
                guild_id=str(interaction.guild_id) if interaction.guild_id else None,
                channel_id=str(interaction.channel_id) if interaction.channel_id else None,
            )
        await safe_interaction_reply(
            interaction,
            ephemeral=True,
            content=(
                "Open this GitHub verification page and enter the code below.\n"
                f"{_suppress_embed_url(device.verification_uri)}\n\n"
                f"Code: `{device.user_code}`\n\n"
                "I will update this interaction when GitHub confirms the authorization."
            ),
        )
        bot.loop.create_task(
            _complete_device_flow(
                services=services,
                interaction=interaction,
                device_code=device.device_code,
                interval=device.interval,
            )
        )

    @exposed_command(
        name="assign",
        description="Assign yourself to an issue or PR and create a review thread.",
    )
    @app_commands.describe(item="GitHub URL, #123, or 123")
    async def assign(interaction: discord.Interaction, item: str) -> None:
        logger.info("Handling /assign user_id=%s item=%s", interaction.user.id, item)
        await interaction.response.defer(thinking=True, ephemeral=True)
        try:
            with services.session_factory() as session:
                result = await services.assignments.assign(
                    session,
                    discord_user_id=str(interaction.user.id),
                    discord_display_name=interaction.user.display_name,
                    item=item,
                    repo=None,
                )
                embed = _create_assignment_embed(session, result)
                starter_content = _assignment_thread_starter_content(interaction, result)
        except UserNotLinked as exc:
            await safe_interaction_reply(interaction, ephemeral=True, content=str(exc))
            return
        except AssignmentError as exc:
            await safe_interaction_reply(interaction, ephemeral=True, content=str(exc))
            return

        try:
            thread = await _create_assignment_thread(interaction, _assignment_thread_title(result))
            await safe_channel_send(thread, content=starter_content, embed=embed)
        except AssignmentThreadError as exc:
            logger.warning("Could not create assignment thread: %s", exc)
            await safe_interaction_reply(interaction, ephemeral=True, content=str(exc))
            return
        except discord.HTTPException:
            logger.exception("Discord failed to create or populate assignment thread")
            await safe_interaction_reply(
                interaction,
                ephemeral=True,
                content=(
                    "I recorded the assignment, but could not create the review thread. "
                    "Please check my thread permissions in this channel."
                ),
            )
            return

        await safe_interaction_reply(
            interaction,
            ephemeral=True,
            content=f"Created review thread: <#{thread.id}>",
        )

    @exposed_command(
        name="assignments",
        description="Show active GitHub and Discord reviewer assignments.",
    )
    async def assignments(interaction: discord.Interaction) -> None:
        logger.info("Handling /assignments user_id=%s", interaction.user.id)
        with services.session_factory() as session:
            rows = _linked_discord_assignment_rows(
                services.assignments.list_active_assignments(
                    session, repo=services.settings.github_default_repo
                )
            )
            content = _format_assignment_rows(session, rows)
        if not rows:
            await safe_interaction_reply(
                interaction, ephemeral=True, content="No active assignments."
            )
            return
        await _send_ephemeral_text_chunks(interaction, content)

    @exposed_command(name="review-report", description="Show the cached GitHub reviewer report.")
    async def review_report(interaction: discord.Interaction) -> None:
        logger.info("Handling /review-report user_id=%s", interaction.user.id)
        repo_full_name = services.settings.github_default_repo
        if not repo_full_name:
            await safe_interaction_reply(
                interaction, ephemeral=True, content="No repository configured."
            )
            return

        await interaction.response.defer(thinking=True)
        with services.session_factory() as session:
            result = services.reports.refresh_from_evaluations(session, repo=repo_full_name)
            report = result.report
        await safe_interaction_followup(
            interaction,
            embeds=[create_summary_embed(report)],
            file=discord.File(str(result.markdown_path), filename=Path(result.markdown_path).name),
            view=ReportSectionView(report_run_id=result.report_run.id, report=report),
        )
        with services.session_factory() as session:
            services.reports.mark_delivered(
                session,
                report_run_id=result.report_run.id,
                discord_channel_id=str(interaction.channel_id) if interaction.channel_id else None,
            )

    @exposed_command(name="ask", description="Ask a question using indexed Discord history.")
    @app_commands.describe(question="Question to answer from indexed context")
    async def ask(interaction: discord.Interaction, question: str) -> None:
        logger.info("Handling /ask user_id=%s", interaction.user.id)
        await interaction.response.defer(thinking=True, ephemeral=True)
        with services.session_factory() as session:
            answer = await services.ask.answer(session, question=question)
        await safe_interaction_followup(interaction, ephemeral=True, content=answer)

    @exposed_command(name="help", description="Show reviewer bot usage.")
    async def help_command(interaction: discord.Interaction) -> None:
        logger.info("Handling /help user_id=%s", interaction.user.id)
        await safe_interaction_reply(
            interaction,
            ephemeral=True,
            content=format_help_text(enabled_commands),
        )


def _format_assignment_rows(session, rows: list[Assignment]) -> str:
    grouped: dict[str, list[str]] = {}
    for row in rows:
        grouped.setdefault(_assignment_owner_label(row), []).append(
            _assignment_item_link(session, row)
        )
    lines: list[str] = []
    if grouped:
        lines.append("Reviewers are currently working on:")
    for owner, items in grouped.items():
        lines.extend(_format_assignment_owner_lines(owner, items))
    return "\n".join(lines)


def _format_assignment_owner_lines(owner: str, items: list[str]) -> list[str]:
    lines: list[str] = []
    current: list[str] = []
    for item in items:
        candidate = [*current, item]
        if len(f"{owner}: {', '.join(candidate)}.") <= DISCORD_MESSAGE_LIMIT:
            current = candidate
            continue
        if current:
            lines.append(f"{owner}: {', '.join(current)}.")
        current = [item]
    if current:
        lines.append(f"{owner}: {', '.join(current)}.")
    return lines


async def _send_ephemeral_text_chunks(interaction: discord.Interaction, content: str) -> None:
    chunks = _split_message_chunks(content)
    first, *rest = chunks
    await safe_interaction_reply(interaction, ephemeral=True, content=first)
    for chunk in rest:
        await safe_interaction_followup(interaction, ephemeral=True, content=chunk)


def _split_message_chunks(content: str) -> list[str]:
    chunks: list[str] = []
    current = ""
    for line in content.splitlines() or [""]:
        next_content = line if not current else f"{current}\n{line}"
        if len(next_content) <= DISCORD_MESSAGE_LIMIT:
            current = next_content
            continue
        if current:
            chunks.append(current)
        current = line
    if current:
        chunks.append(current)
    return chunks or [""]


def _linked_discord_assignment_rows(rows: list[Assignment]) -> list[Assignment]:
    return [row for row in rows if row.discord_user_id and row.github_login]


def _is_allowed_command_channel(
    interaction: discord.Interaction, configured_channel_id: int | None
) -> bool:
    return configured_channel_id is not None and interaction.channel_id == configured_channel_id


def _command_channel_limit_message(configured_channel_id: int | None) -> str:
    if configured_channel_id is None:
        return "Bot commands are disabled because `DISCORD_CHANNEL_ID` is not configured."
    return f"Bot commands are only available in <#{configured_channel_id}>."


class AssignmentThreadError(RuntimeError):
    pass


async def _create_assignment_thread(
    interaction: discord.Interaction, thread_title: str
) -> discord.Thread:
    channel = interaction.channel
    if isinstance(channel, discord.Thread):
        channel = channel.parent
    if not isinstance(channel, discord.TextChannel):
        raise AssignmentThreadError(
            "Run `/assign` in a server text channel where I can create a review thread."
        )
    try:
        return await channel.create_thread(
            name=thread_title,
            type=discord.ChannelType.public_thread,
            reason=f"Reviewer assignment created by {interaction.user}",
        )
    except discord.Forbidden as exc:
        raise AssignmentThreadError(
            "I could not create a review thread. Please grant me Create Public Threads "
            "and Send Messages in Threads for this channel."
        ) from exc


def _assignment_thread_title(result: AssignmentResult) -> str:
    label = "PR" if result.item_type == "pr" else "Issue"
    return f"{label} #{result.item_number}"


def _assignment_thread_starter_content(
    interaction: discord.Interaction, result: AssignmentResult
) -> str:
    if not result.github_login:
        raise ValueError("Assignment thread starter requires a linked GitHub login.")
    thread_title = _assignment_thread_title(result)
    github_profile_url = f"https://github.com/{result.github_login}"
    return (
        f"{interaction.user.mention} "
        f"[{result.github_login}](<{github_profile_url}>) is handling "
        f"[{thread_title}](<{result.url}>)"
    )


def _create_assignment_embed(session, result: AssignmentResult) -> discord.Embed:
    item = session.scalar(
        select(GitHubItem).where(
            GitHubItem.repo_full_name == result.repo_full_name,
            GitHubItem.number == result.item_number,
        )
    )
    evaluation = session.scalar(
        select(ItemEvaluation).where(
            ItemEvaluation.repo_full_name == result.repo_full_name,
            ItemEvaluation.item_number == result.item_number,
            ItemEvaluation.status == "completed",
        )
    )
    summary = _assignment_summary(item, evaluation)
    title = item.title if item and item.title else result.title or _assignment_thread_title(result)
    report_item = ReportItemOutput(
        repo=result.repo_full_name,
        number=result.item_number,
        type=result.item_type,  # type: ignore[arg-type]
        url=(item.url if item and item.url else result.url),
        title=title,
        section=evaluation.section if evaluation else "",
        summary=summary,
        suggested_action=evaluation.suggested_action if evaluation else "",
    )
    return create_report_item_embed(report_item)


def _assignment_summary(item: GitHubItem | None, evaluation: ItemEvaluation | None) -> str:
    if evaluation and evaluation.summary:
        return evaluation.summary
    if item and item.body_excerpt:
        return item.body_excerpt
    return "No LLM summary is available yet."


def format_help_text(enabled_commands: set[str]) -> str:
    lines = ["**Reviewer bot commands**"]
    for command in _help_command_order():
        if command not in enabled_commands:
            continue
        lines.extend(_help_section(command))
    lines.append(
        "Weekly report runs Monday 10:00 Europe/Paris. Bot messages never ping users. "
        "When review is complete, notify the maintainer in chat manually."
    )
    return "\n".join(lines)


def _help_command_order() -> list[str]:
    return ["assign", "review-report", "assignments", "link-github", "ask", "help"]


def _help_section(command: str) -> list[str]:
    sections = {
        "assign": [
            "",
            "`/assign item:<issue-or-pr>`",
            "Assign an open GitHub issue or PR to yourself and create a review thread.",
            "Argument:",
            "- `item`: GitHub issue/PR URL, `#<number>`, or `<number>`.",
            "Examples:",
            "- `/assign item:https://github.com/huggingface/lerobot/pull/3610`",
            "- `/assign item:#3610`",
            "- `/assign item:3610`",
        ],
        "review-report": [
            "",
            "`/review-report`",
            "Show the latest reviewer dashboard and attach the full Markdown report.",
        ],
        "assignments": [
            "",
            "`/assignments`",
            "List active reviewer assignments for users linked to Discord accounts.",
        ],
        "link-github": [
            "",
            "`/link-github`",
            "Verify and link your Discord account to GitHub.",
        ],
        "ask": [
            "",
            "`/ask question:<text>`",
            "Ask a question using indexed Discord channel history.",
        ],
        "help": [
            "",
            "`/help`",
            "Show this help message.",
        ],
    }
    return sections.get(command, [])


def _suppress_embed_url(url: str) -> str:
    return f"<{url}>"


def _assignment_owner_label(row: Assignment) -> str:
    if row.discord_user_id:
        return f"<@{row.discord_user_id}>"
    if row.github_login:
        return f"[{row.github_login}](https://github.com/{row.github_login})"
    return f"@{row.discord_display_name or 'unknown'}"


def _assignment_item_link(session, row: Assignment) -> str:
    item = session.scalar(
        select(GitHubItem).where(
            GitHubItem.repo_full_name == row.repo_full_name,
            GitHubItem.number == row.item_number,
        )
    )
    url = item.url if item and item.url else _fallback_item_url(row)
    return f"[#{row.item_number}](<{url}>)"


def _fallback_item_url(row: Assignment) -> str:
    kind = "pull" if row.item_type == "pr" else "issues"
    return f"https://github.com/{row.repo_full_name}/{kind}/{row.item_number}"


async def _complete_device_flow(
    *,
    services,
    interaction: discord.Interaction,
    device_code: str,
    interval: int,
) -> None:
    try:
        with services.session_factory() as session:
            result = await services.oauth.wait_for_device_flow(
                session,
                device_code=device_code,
                interval=interval,
            )
    except Exception as exc:  # noqa: BLE001
        await safe_interaction_followup(
            interaction,
            ephemeral=True,
            content=f"GitHub verification failed: {exc}",
        )
        return
    await safe_interaction_followup(
        interaction,
        ephemeral=True,
        content=f"GitHub account linked: `{result.github_login}`.",
    )
