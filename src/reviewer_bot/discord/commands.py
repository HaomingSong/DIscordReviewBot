from __future__ import annotations

import io
import logging
from pathlib import Path

import discord
from discord import app_commands
from sqlalchemy import select

from reviewer_bot.assignments.service import AssignmentError
from reviewer_bot.db.models import Assignment, GitHubItem
from reviewer_bot.discord.views import ReportSectionView
from reviewer_bot.reports.renderer import create_summary_embed
from reviewer_bot.safe_discord import safe_interaction_followup, safe_interaction_reply

logger = logging.getLogger(__name__)
DISCORD_CONTENT_LIMIT = 2000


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
            return tree.command(name=name, **kwargs)(func)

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

    @exposed_command(name="assign", description="Add a local reviewer assignment for yourself.")
    @app_commands.describe(item="GitHub URL, #123, or 123")
    async def assign(interaction: discord.Interaction, item: str) -> None:
        logger.info("Handling /assign user_id=%s item=%s", interaction.user.id, item)
        try:
            with services.session_factory() as session:
                await services.assignments.assign(
                    session,
                    discord_user_id=str(interaction.user.id),
                    discord_display_name=interaction.user.display_name,
                    item=item,
                    repo=None,
                )
                rows = [
                    row
                    for row in services.assignments.list_active_assignments(
                        session, repo=services.settings.github_default_repo
                    )
                    if row.discord_user_id == str(interaction.user.id)
                ]
                content = _format_assignment_rows(session, rows)
        except AssignmentError as exc:
            await safe_interaction_reply(interaction, ephemeral=True, content=str(exc))
            return
        await _send_assignment_text(
            interaction,
            content=content,
            rows=rows,
            filename="my-assignments.md",
            selected_format="compact",
        )

    @exposed_command(
        name="assignments",
        description="Show active GitHub and Discord reviewer assignments.",
    )
    @app_commands.describe(format="compact or detail")
    @app_commands.choices(
        format=[
            app_commands.Choice(name="compact", value="compact"),
            app_commands.Choice(name="detail", value="detail"),
        ]
    )
    async def assignments(
        interaction: discord.Interaction,
        format: app_commands.Choice[str] | None = None,
    ) -> None:
        logger.info("Handling /assignments user_id=%s", interaction.user.id)
        selected_format = format.value if format else "compact"
        with services.session_factory() as session:
            rows = services.assignments.list_active_assignments(
                session, repo=services.settings.github_default_repo
            )
            content = (
                _format_assignment_rows_detail(session, rows)
                if selected_format == "detail"
                else _format_assignment_rows(session, rows)
            )
        if not rows:
            await safe_interaction_reply(
                interaction, ephemeral=True, content="No active assignments."
            )
            return
        await _send_assignment_text(
            interaction,
            content=content,
            rows=rows,
            filename=f"assignments-{selected_format}.md",
            selected_format=selected_format,
            ephemeral=True,
        )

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
    return "\n".join(f"{owner}: {', '.join(items)}" for owner, items in grouped.items())


def _format_assignment_rows_detail(session, rows: list[Assignment]) -> str:
    lines = []
    for row in rows:
        lines.append(
            f"{_assignment_owner_label(row)}: {_assignment_item_link(session, row)} "
            f"({row.item_type}, {row.source})"
        )
    return "\n".join(lines)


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
            "Assign an open GitHub issue or PR to yourself.",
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
            "`/assignments [format]`",
            "List active reviewer assignments. `format` can be `compact` or `detail`.",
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


async def _send_assignment_text(
    interaction: discord.Interaction,
    *,
    content: str,
    rows: list[Assignment],
    filename: str,
    selected_format: str,
    ephemeral: bool = False,
) -> None:
    if len(content) <= DISCORD_CONTENT_LIMIT:
        await safe_interaction_reply(interaction, ephemeral=ephemeral, content=content)
        return

    logger.info(
        "Assignment response exceeded Discord content limit; sending attachment rows=%s chars=%s",
        len(rows),
        len(content),
    )
    await safe_interaction_reply(
        interaction,
        ephemeral=ephemeral,
        content=_assignment_attachment_summary(rows, selected_format=selected_format),
        file=_markdown_file(content, filename=filename),
    )


def _assignment_attachment_summary(rows: list[Assignment], *, selected_format: str) -> str:
    owner_count = len({_assignment_owner_key(row) for row in rows})
    return (
        f"Active assignments: {len(rows)} item(s) across {owner_count} reviewer(s). "
        f"The `{selected_format}` list is attached because it exceeds Discord's "
        f"{DISCORD_CONTENT_LIMIT}-character message limit."
    )


def _assignment_owner_key(row: Assignment) -> str:
    return row.discord_user_id or row.github_login or row.discord_display_name or "unknown"


def _markdown_file(content: str, *, filename: str) -> discord.File:
    return discord.File(io.BytesIO(content.encode("utf-8")), filename=filename)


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
    return f"#{row.item_number} {_suppress_embed_url(url)}"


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
