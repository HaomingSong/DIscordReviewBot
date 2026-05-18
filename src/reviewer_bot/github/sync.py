from __future__ import annotations

import logging
from datetime import datetime
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.orm import Session

from reviewer_bot.assignments.service import upsert_assignment, upsert_github_item
from reviewer_bot.db.models import Assignment, GitHubItem, SyncCursor, User, utcnow
from reviewer_bot.github.client import GitHubItemDTO

logger = logging.getLogger(__name__)


class GitHubSyncClientProtocol(Protocol):
    async def list_open_items_page(
        self, repo_full_name: str, *, page: int, per_page: int = 100
    ) -> list[GitHubItemDTO]: ...

    async def search_count(self, query: str) -> int: ...


class ItemEvaluationQueueProtocol(Protocol):
    def enqueue_item(self, session: Session, item: GitHubItem): ...


class GitHubSyncService:
    def __init__(
        self,
        *,
        github: GitHubSyncClientProtocol,
        evaluations: ItemEvaluationQueueProtocol | None = None,
    ) -> None:
        self.github = github
        self.evaluations = evaluations

    async def sync_repo(
        self,
        session: Session,
        *,
        repo: str,
        since: datetime | None = None,
        per_page: int = 100,
    ) -> int:
        synced = 0
        page = 1
        remote_open_numbers: set[int] = set()
        open_issue_count = 0
        open_pr_count = 0
        full_cycle = False
        logger.info("Starting GitHub sync for %s", repo)
        while True:
            page_items = await self.github.list_open_items_page(repo, page=page, per_page=per_page)
            if not page_items:
                full_cycle = True
                break
            logger.info(
                "Fetched GitHub open item page repo=%s page=%s count=%s",
                repo,
                page,
                len(page_items),
            )
            for dto in page_items:
                remote_open_numbers.add(dto.number)
                if dto.type == "pr":
                    open_pr_count += 1
                else:
                    open_issue_count += 1
                changed = self._is_new_or_changed(session, dto)
                github_item = upsert_github_item(session, dto)
                self._sync_github_assignments(session, dto)
                if changed and self.evaluations is not None:
                    self.evaluations.enqueue_item(session, github_item)
                synced += 1
            session.commit()
            if len(page_items) < per_page:
                full_cycle = True
                break
            page += 1

        if full_cycle:
            self._mark_missing_items_closed(
                session,
                repo=repo,
                remote_open_numbers=remote_open_numbers,
            )
            self._set_cursor(
                session,
                repo=repo,
                name="issues_open_count",
                value=str(open_issue_count),
            )
            self._set_cursor(session, repo=repo, name="prs_open_count", value=str(open_pr_count))
            session.commit()
            await self._update_closed_counts(session, repo=repo)
            session.commit()

        self._set_cursor(session, repo=repo, name="last_github_sync_at", value=utcnow().isoformat())
        session.commit()
        logger.info(
            "Completed GitHub sync for %s synced=%s open_issues=%s open_prs=%s full_cycle=%s",
            repo,
            synced,
            open_issue_count,
            open_pr_count,
            full_cycle,
        )
        return synced

    @staticmethod
    def _is_new_or_changed(session: Session, dto: GitHubItemDTO) -> bool:
        existing = session.scalar(
            select(GitHubItem).where(
                GitHubItem.repo_full_name == dto.repo_full_name,
                GitHubItem.number == dto.number,
            )
        )
        if existing is None:
            return True
        return existing.updated_at_github != dto.updated_at_github or existing.state != dto.state

    def _sync_github_assignments(self, session: Session, dto: GitHubItemDTO) -> None:
        existing = list(
            session.scalars(
                select(Assignment).where(
                    Assignment.repo_full_name == dto.repo_full_name,
                    Assignment.item_number == dto.number,
                    Assignment.source.like("github:%"),
                )
            )
        )
        if not dto.assignees:
            for assignment in existing:
                assignment.status = "inactive"
                assignment.updated_at = utcnow()
                session.add(assignment)
            return

        active_sources = set()
        for login in dto.assignees:
            source = f"github:{login}"
            active_sources.add(source)
            user = session.scalar(select(User).where(User.github_login == login))
            upsert_assignment(
                session,
                dto=dto,
                discord_user_id=user.discord_user_id if user else "",
                discord_display_name=user.discord_display_name if user else "",
                github_login=login,
                source=source,
                expires_at=None,
            )
        for assignment in existing:
            if assignment.source not in active_sources:
                assignment.status = "inactive"
                assignment.updated_at = utcnow()
                session.add(assignment)

    def _mark_missing_items_closed(
        self, session: Session, *, repo: str, remote_open_numbers: set[int]
    ) -> None:
        rows = session.scalars(
            select(GitHubItem).where(
                GitHubItem.repo_full_name == repo,
                GitHubItem.state == "open",
            )
        )
        now = utcnow()
        for row in rows:
            if row.number in remote_open_numbers:
                continue
            row.state = "closed"
            row.last_synced_at = now
            session.add(row)

    async def _update_closed_counts(self, session: Session, *, repo: str) -> None:
        issue_query = f"repo:{repo} is:issue is:closed"
        pr_query = f"repo:{repo} is:pr is:closed"
        try:
            issues_closed = await self.github.search_count(issue_query)
            prs_closed = await self.github.search_count(pr_query)
        except Exception:
            logger.exception("Failed to update GitHub closed counts for %s", repo)
            return
        self._set_cursor(session, repo=repo, name="issues_closed_count", value=str(issues_closed))
        self._set_cursor(
            session,
            repo=repo,
            name="prs_closed_or_merged_count",
            value=str(prs_closed),
        )

    @staticmethod
    def _set_cursor(session: Session, *, repo: str, name: str, value: str) -> None:
        cursor = session.scalar(
            select(SyncCursor).where(
                SyncCursor.repo_full_name == repo,
                SyncCursor.cursor_name == name,
            )
        )
        if cursor is None:
            cursor = SyncCursor(repo_full_name=repo, cursor_name=name)
        cursor.cursor_value = value
        cursor.updated_at = utcnow()
        session.add(cursor)


def _build_query(repo: str, item_type: str, since: datetime | None) -> str:
    query = f"repo:{repo} is:{item_type} is:open"
    if since is not None:
        query += f" updated:>={since.date().isoformat()}"
    return query
