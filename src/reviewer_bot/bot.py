from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from dataclasses import dataclass
from datetime import UTC

import discord
from aiohttp import web
from sqlalchemy.orm import Session, sessionmaker

from reviewer_bot.ask import AskService
from reviewer_bot.assignments import AssignmentService
from reviewer_bot.config import Settings
from reviewer_bot.db import create_db_engine, create_session_factory, init_db
from reviewer_bot.discord.commands import register_commands
from reviewer_bot.discord.message_ingest import index_message, maybe_create_soft_claims
from reviewer_bot.github import GitHubClient, GitHubOAuthService, GitHubSyncService
from reviewer_bot.github.client import GitHubRateLimitError
from reviewer_bot.llm.client import OpenAICompatibleLLMClient
from reviewer_bot.reports.evaluations import ItemEvaluationService
from reviewer_bot.reports.generator import ReportService
from reviewer_bot.scheduler import acquire_lock, create_scheduler, release_lock

logger = logging.getLogger(__name__)
discord_logger = logging.getLogger("reviewer_bot.discord.runtime")
github_logger = logging.getLogger("reviewer_bot.github.runtime")
llm_logger = logging.getLogger("reviewer_bot.llm.runtime")


@dataclass
class ReviewerServices:
    settings: Settings
    session_factory: sessionmaker[Session]
    github: GitHubClient
    github_sync: GitHubSyncService
    oauth: GitHubOAuthService
    llm: OpenAICompatibleLLMClient
    assignments: AssignmentService
    reports: ReportService
    evaluations: ItemEvaluationService
    ask: AskService


class ReviewerBot(discord.Client):
    def __init__(self, *, services: ReviewerServices) -> None:
        intents = discord.Intents.default()
        intents.message_content = True
        intents.messages = True
        intents.guilds = True
        super().__init__(intents=intents, proxy=services.settings.discord_proxy)
        self.services = services
        self.tree = discord.app_commands.CommandTree(self)
        self._web_runner: web.AppRunner | None = None
        self._scheduler = None
        self._background_tasks: list[asyncio.Task] = []
        register_commands(self)

    async def setup_hook(self) -> None:
        if self.services.settings.github_oauth_flow == "callback":
            await self._start_oauth_server()
        await self._sync_commands()
        self._scheduler = create_scheduler(
            session_factory=self.services.session_factory,
            weekly_job=self._weekly_report_job,
            test_interval_seconds=self.services.settings.scheduler_test_interval_seconds,
        )
        self._scheduler.start()
        self._start_background_tasks()
        await self._backfill_history()

    async def _sync_commands(self) -> None:
        if self.services.settings.discord_guild_id:
            guild = discord.Object(id=self.services.settings.discord_guild_id)
            self.tree.copy_global_to(guild=guild)
            try:
                await self.tree.sync(guild=guild)
            except discord.Forbidden as exc:
                raise RuntimeError(
                    "Failed to sync slash commands to DISCORD_GUILD_ID="
                    f"{self.services.settings.discord_guild_id}. Ensure the bot is invited "
                    "to that server with both 'bot' and 'applications.commands' OAuth2 scopes, "
                    "and ensure DISCORD_GUILD_ID is the server ID, not a channel ID."
                ) from exc
        else:
            try:
                await self.tree.sync()
            except discord.Forbidden as exc:
                raise RuntimeError(
                    "Failed to sync global slash commands. Ensure the bot was invited with "
                    "the 'applications.commands' OAuth2 scope."
                ) from exc

    async def close(self) -> None:
        for task in self._background_tasks:
            task.cancel()
        if self._background_tasks:
            with contextlib.suppress(Exception):
                await asyncio.gather(*self._background_tasks, return_exceptions=True)
        if self._scheduler:
            self._scheduler.shutdown(wait=False)
        if self._web_runner:
            await self._web_runner.cleanup()
        await self.services.github.aclose()
        await self.services.oauth.oauth_client.aclose()
        await self.services.llm.aclose()
        await super().close()

    def _start_background_tasks(self) -> None:
        if not self.services.settings.github_default_repo:
            return
        self._background_tasks.append(
            asyncio.create_task(self._github_sync_loop(), name="github-sync-loop")
        )
        self._background_tasks.append(
            asyncio.create_task(self._evaluation_loop(), name="llm-evaluation-loop")
        )

    async def _github_sync_loop(self) -> None:
        repo = self.services.settings.github_default_repo
        interval = self.services.settings.github_sync_interval_seconds
        while not self.is_closed():
            try:
                with self.services.session_factory() as session:
                    count = await self.services.github_sync.sync_repo(session, repo=repo)
                github_logger.info(
                    "GitHub background sync cached %s open items for %s", count, repo
                )
            except GitHubRateLimitError as exc:
                sleep_seconds = interval
                if exc.reset_epoch is not None:
                    sleep_seconds = max(60, exc.reset_epoch - int(time.time()))
                github_logger.warning(
                    "GitHub rate limit reached; delaying sync for %s seconds",
                    sleep_seconds,
                )
                await self._sleep_or_closed(sleep_seconds)
                continue
            except asyncio.CancelledError:
                raise
            except Exception:
                github_logger.exception("GitHub background sync failed")
                await self._sleep_or_closed(min(300, interval))
                continue
            await self._sleep_or_closed(interval)

    async def _evaluation_loop(self) -> None:
        repo = self.services.settings.github_default_repo
        with self.services.session_factory() as session:
            enqueued = self.services.evaluations.enqueue_missing_open_items(session, repo=repo)
            reset = self.services.evaluations.reset_interrupted_jobs(session)
        if enqueued:
            llm_logger.info("Queued %s cached GitHub item(s) for LLM evaluation", enqueued)
        if reset:
            llm_logger.info("Reset %s interrupted LLM item evaluation job(s)", reset)
        poll_seconds = self.services.settings.llm_worker_poll_seconds
        while not self.is_closed():
            try:
                with self.services.session_factory() as session:
                    processed = await self.services.evaluations.process_next_pending(session)
            except asyncio.CancelledError:
                raise
            except Exception:
                llm_logger.exception("LLM evaluation worker failed")
                await self._sleep_or_closed(max(5, poll_seconds))
                continue
            if not processed:
                await self._sleep_or_closed(poll_seconds)

    async def _sleep_or_closed(self, seconds: float) -> None:
        try:
            await asyncio.sleep(seconds)
        except asyncio.CancelledError:
            raise

    async def on_ready(self) -> None:
        discord_logger.info("Discord bot connected as %s", self.user)

    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot:
            return
        configured_channel_id = self.services.settings.discord_channel_id
        if configured_channel_id and message.channel.id != configured_channel_id:
            return
        discord_logger.info(
            "Indexing Discord message guild_id=%s channel_id=%s author_id=%s message_id=%s",
            message.guild.id if message.guild else None,
            message.channel.id,
            message.author.id,
            message.id,
        )
        with self.services.session_factory() as session:
            index_message(
                session,
                message_id=str(message.id),
                guild_id=str(message.guild.id) if message.guild else None,
                channel_id=str(message.channel.id),
                author_id=str(message.author.id),
                author_display_name=message.author.display_name,
                content=message.content,
                created_at=message.created_at.astimezone(UTC),
            )
            maybe_create_soft_claims(
                session,
                assignment_service=self.services.assignments,
                content=message.content,
                author_id=str(message.author.id),
                author_display_name=message.author.display_name,
                default_repo=self.services.settings.github_default_repo,
            )

    async def _start_oauth_server(self) -> None:
        app = web.Application()
        app.add_routes([web.get("/oauth/github/callback", self._oauth_callback)])
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(
            runner,
            self.services.settings.local_http_host,
            self.services.settings.local_http_port,
        )
        await site.start()
        self._web_runner = runner
        logger.info(
            "OAuth callback server listening on %s:%s",
            self.services.settings.local_http_host,
            self.services.settings.local_http_port,
        )

    async def _oauth_callback(self, request: web.Request) -> web.Response:
        code = request.query.get("code")
        state = request.query.get("state")
        if not code or not state:
            return web.Response(text="Missing code or state.", status=400)
        try:
            with self.services.session_factory() as session:
                result = await self.services.oauth.complete_callback(
                    session, code=code, state=state
                )
        except Exception as exc:  # noqa: BLE001
            logger.exception("GitHub OAuth callback failed")
            return web.Response(text=f"GitHub OAuth failed: {exc}", status=400)
        return web.Response(
            text=f"GitHub account linked: {result.github_login}. You can close this page.",
            content_type="text/plain",
        )

    async def _backfill_history(self) -> None:
        channel_id = self.services.settings.discord_channel_id
        if not channel_id:
            return
        channel = self.get_channel(channel_id)
        if channel is None:
            try:
                channel = await self.fetch_channel(channel_id)
            except discord.DiscordException:
                discord_logger.warning(
                    "Could not fetch configured channel for backfill", exc_info=True
                )
                return
        if not isinstance(channel, discord.TextChannel):
            return
        limit = self.services.settings.discord_history_backfill_limit
        discord_logger.info("Backfilling Discord history channel_id=%s limit=%s", channel_id, limit)
        async for message in channel.history(limit=limit):
            if message.author.bot:
                continue
            with self.services.session_factory() as session:
                index_message(
                    session,
                    message_id=str(message.id),
                    guild_id=str(message.guild.id) if message.guild else None,
                    channel_id=str(message.channel.id),
                    author_id=str(message.author.id),
                    author_display_name=message.author.display_name,
                    content=message.content,
                    created_at=message.created_at.astimezone(UTC),
                )

    async def _weekly_report_job(self) -> None:
        repo = self.services.settings.github_default_repo
        channel_id = self.services.settings.discord_channel_id
        if not repo or not channel_id:
            return
        lock_name = f"weekly-report:{repo}"
        with self.services.session_factory() as session:
            locked = acquire_lock(session, lock_name=lock_name, ttl_seconds=1800)
        if not locked:
            return
        channel = self.get_channel(channel_id) or await self.fetch_channel(channel_id)
        try:
            with self.services.session_factory() as session:
                since = self.services.reports.last_successful_report_at(session, repo=repo)
                result = self.services.reports.refresh_from_evaluations(
                    session,
                    repo=repo,
                    range_start=since,
                )
            from reviewer_bot.discord.views import ReportSectionView
            from reviewer_bot.reports.renderer import create_summary_embed
            from reviewer_bot.safe_discord import safe_channel_send

            sent = await safe_channel_send(
                channel,
                embeds=[create_summary_embed(result.report)],
                file=discord.File(str(result.markdown_path), filename=result.markdown_path.name),
                view=ReportSectionView(report_run_id=result.report_run.id, report=result.report),
            )
            with self.services.session_factory() as session:
                self.services.reports.mark_delivered(
                    session,
                    report_run_id=result.report_run.id,
                    discord_channel_id=str(channel_id),
                    discord_message_id=str(sent.id) if getattr(sent, "id", None) else None,
                    attachment_url=_first_attachment_url(sent),
                )
        finally:
            with self.services.session_factory() as session:
                release_lock(session, lock_name=lock_name)


def _first_attachment_url(message) -> str | None:
    attachments = getattr(message, "attachments", None) or []
    if not attachments:
        return None
    return getattr(attachments[0], "url", None)


def build_services(settings: Settings) -> ReviewerServices:
    engine = create_db_engine(settings.database_url)
    init_db(engine)
    session_factory = create_session_factory(engine)
    github = GitHubClient(
        "",
        request_interval_seconds=settings.github_anonymous_request_interval_seconds,
    )
    oauth = GitHubOAuthService(
        client_id=settings.github_oauth_client_id,
        client_secret=settings.github_oauth_client_secret,
        callback_url=settings.github_oauth_callback_url,
        state_ttl_seconds=settings.oauth_state_ttl_seconds,
    )
    llm = OpenAICompatibleLLMClient(
        base_url=settings.llm_base_url,
        api_key=settings.llm_api_key,
        model=settings.llm_model,
        temperature=settings.llm_temperature,
        max_output_tokens=settings.llm_max_output_tokens,
    )
    evaluations = ItemEvaluationService(llm=llm)
    github_sync = GitHubSyncService(github=github, evaluations=evaluations)
    assignments = AssignmentService(
        github=github,
        configured_repos=settings.configured_repos,
        default_repo=settings.github_default_repo or None,
        soft_claim_ttl_days=settings.discord_soft_claim_ttl_days,
    )
    reports = ReportService(
        llm=llm,
        reports_dir=settings.reports_dir,
        max_markdown_files=settings.reports_max_markdown_files,
    )
    ask = AskService()
    return ReviewerServices(
        settings=settings,
        session_factory=session_factory,
        github=github,
        github_sync=github_sync,
        oauth=oauth,
        llm=llm,
        assignments=assignments,
        reports=reports,
        evaluations=evaluations,
        ask=ask,
    )
