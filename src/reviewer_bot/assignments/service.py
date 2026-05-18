from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, timedelta
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.orm import Session

from reviewer_bot.db.models import Assignment, GitHubItem, User, utcnow
from reviewer_bot.github.client import GitHubItemDTO
from reviewer_bot.github.parsing import parse_item_ref


class AssignmentError(RuntimeError):
    pass


class UserNotLinked(AssignmentError):
    pass


class RepoResolutionError(AssignmentError):
    pass


class ItemUnavailable(AssignmentError):
    pass


class ItemAlreadyAssigned(AssignmentError):
    pass


class UserNotAssignable(AssignmentError):
    pass


class AssigneeWriteFailed(AssignmentError):
    pass


class GitHubClientProtocol(Protocol):
    async def fetch_item(
        self, repo_full_name: str, number: int, item_type: str | None = None
    ) -> GitHubItemDTO: ...

    async def check_assignable(self, repo_full_name: str, login: str) -> bool: ...

    async def add_assignee(self, repo_full_name: str, number: int, login: str) -> None: ...


@dataclass(frozen=True)
class AssignmentResult:
    repo_full_name: str
    item_number: int
    item_type: str
    github_login: str | None
    url: str
    title: str


class AssignmentService:
    def __init__(
        self,
        *,
        github: GitHubClientProtocol,
        configured_repos: list[str],
        default_repo: str | None,
        soft_claim_ttl_days: int = 14,
    ) -> None:
        self.github = github
        self.configured_repos = configured_repos
        self.default_repo = default_repo
        self.soft_claim_ttl_days = soft_claim_ttl_days

    async def assign(
        self,
        session: Session,
        *,
        discord_user_id: str,
        discord_display_name: str,
        item: str,
        repo: str | None = None,
    ) -> AssignmentResult:
        user = session.scalar(select(User).where(User.discord_user_id == discord_user_id))
        if user is None or not user.github_login:
            raise UserNotLinked(
                "Please link your GitHub account with `/link-github` before using `/assign`."
            )

        parsed = parse_item_ref(item, repo=repo)
        repo_full_name = self._resolve_repo(parsed.repo_full_name)
        cached_item = session.scalar(
            select(GitHubItem).where(
                GitHubItem.repo_full_name == repo_full_name,
                GitHubItem.number == parsed.number,
            )
        )
        if cached_item is not None:
            self._validate_cached_item_available(cached_item)
            item_type = cached_item.type
            url = cached_item.url
            title = cached_item.title
        else:
            raise ItemUnavailable(
                "Item is not in the local open issue/PR cache yet. "
                "Wait for the next GitHub sync, then try `/assign` again."
            )

        self._reject_conflicting_local_assignments(
            session,
            repo_full_name=repo_full_name,
            item_number=parsed.number,
            discord_user_id=discord_user_id,
            github_login=user.github_login,
        )
        assignment = self._upsert_manual_assignment(
            session,
            repo_full_name=repo_full_name,
            item_number=parsed.number,
            item_type=item_type,
            discord_user_id=discord_user_id,
            discord_display_name=discord_display_name,
            github_login=user.github_login,
            expires_at=None,
        )
        session.commit()
        return AssignmentResult(
            repo_full_name=repo_full_name,
            item_number=assignment.item_number,
            item_type=assignment.item_type,
            github_login=assignment.github_login,
            url=url,
            title=title,
        )

    def create_soft_claim(
        self,
        session: Session,
        *,
        repo_full_name: str,
        item_number: int,
        item_type: str,
        discord_user_id: str,
        discord_display_name: str,
        github_login: str | None = None,
    ) -> Assignment:
        expires_at = utcnow() + timedelta(days=self.soft_claim_ttl_days)
        assignment = session.scalar(
            select(Assignment).where(
                Assignment.repo_full_name == repo_full_name,
                Assignment.item_number == item_number,
                Assignment.source == "discord_soft_claim",
            )
        )
        now = utcnow()
        if assignment is None:
            assignment = Assignment(
                repo_full_name=repo_full_name,
                item_number=item_number,
                item_type=item_type,
                source="discord_soft_claim",
                claimed_at=now,
            )
        assignment.discord_user_id = discord_user_id
        assignment.discord_display_name = discord_display_name
        assignment.github_login = github_login
        assignment.status = "active"
        assignment.expires_at = expires_at
        assignment.updated_at = now
        session.add(assignment)
        session.commit()
        return assignment

    def list_active_assignments(
        self, session: Session, *, repo: str | None = None
    ) -> list[Assignment]:
        now = utcnow()
        statement = select(Assignment).where(Assignment.status == "active")
        if repo:
            statement = statement.where(Assignment.repo_full_name == repo)
        assignments = list(session.scalars(statement))
        return [
            assignment
            for assignment in assignments
            if assignment.expires_at is None or _as_aware(assignment.expires_at) > now
        ]

    def _resolve_repo(self, repo: str | None) -> str:
        if repo:
            if self.configured_repos and repo not in self.configured_repos:
                raise RepoResolutionError(f"Repository is not configured: {repo}")
            return repo
        if len(self.configured_repos) == 1:
            return self.configured_repos[0]
        if self.default_repo:
            return self.default_repo
        raise RepoResolutionError("Specify repo when multiple repositories are configured.")

    @staticmethod
    def _validate_item_available(dto: GitHubItemDTO) -> None:
        if dto.state != "open":
            raise ItemUnavailable("Item is not open.")
        if dto.type == "pr" and dto.merged_at is not None:
            raise ItemUnavailable("PR has already been merged.")

    @staticmethod
    def _validate_cached_item_available(item: GitHubItem) -> None:
        if item.state != "open":
            raise ItemUnavailable("Item is not open.")
        if item.type == "pr" and item.merged_at is not None:
            raise ItemUnavailable("PR has already been merged.")

    def _reject_conflicting_assignments(
        self, session: Session, dto: GitHubItemDTO, discord_user_id: str, github_login: str
    ) -> None:
        other_assignees = [login for login in dto.assignees if login != github_login]
        if other_assignees:
            raise ItemAlreadyAssigned(f"Already assigned to {', '.join(other_assignees)}.")

        now = utcnow()
        claims = session.scalars(
            select(Assignment).where(
                Assignment.repo_full_name == dto.repo_full_name,
                Assignment.item_number == dto.number,
                Assignment.status == "active",
                Assignment.source == "discord_soft_claim",
            )
        )
        for claim in claims:
            if claim.expires_at is not None and _as_aware(claim.expires_at) <= now:
                continue
            if claim.discord_user_id != discord_user_id:
                owner = claim.discord_display_name or claim.github_login or claim.discord_user_id
                raise ItemAlreadyAssigned(f"Discord soft-claimed by {owner}.")

    def _reject_conflicting_local_assignments(
        self,
        session: Session,
        *,
        repo_full_name: str,
        item_number: int,
        discord_user_id: str,
        github_login: str | None,
    ) -> None:
        now = utcnow()
        rows = session.scalars(
            select(Assignment).where(
                Assignment.repo_full_name == repo_full_name,
                Assignment.item_number == item_number,
                Assignment.status == "active",
            )
        )
        for row in rows:
            if row.expires_at is not None and _as_aware(row.expires_at) <= now:
                continue
            if row.discord_user_id == discord_user_id:
                continue
            if github_login and row.github_login == github_login:
                continue
            owner = row.discord_display_name or row.github_login or row.discord_user_id
            raise ItemAlreadyAssigned(f"Already assigned to {owner}.")

    @staticmethod
    def _upsert_manual_assignment(
        session: Session,
        *,
        repo_full_name: str,
        item_number: int,
        item_type: str,
        discord_user_id: str,
        discord_display_name: str,
        github_login: str | None,
        expires_at,
    ) -> Assignment:
        assignment = session.scalar(
            select(Assignment).where(
                Assignment.repo_full_name == repo_full_name,
                Assignment.item_number == item_number,
                Assignment.source == "discord_manual",
            )
        )
        now = utcnow()
        if assignment is None:
            assignment = Assignment(
                repo_full_name=repo_full_name,
                item_number=item_number,
                item_type=item_type,
                source="discord_manual",
                claimed_at=now,
            )
        assignment.item_type = item_type
        assignment.discord_user_id = discord_user_id
        assignment.discord_display_name = discord_display_name
        assignment.github_login = github_login
        assignment.status = "active"
        assignment.expires_at = expires_at
        assignment.updated_at = now
        session.add(assignment)
        return assignment


def upsert_github_item(session: Session, dto: GitHubItemDTO) -> GitHubItem:
    item = session.scalar(
        select(GitHubItem).where(
            GitHubItem.repo_full_name == dto.repo_full_name,
            GitHubItem.number == dto.number,
        )
    )
    now = utcnow()
    if item is None:
        item = GitHubItem(repo_full_name=dto.repo_full_name, number=dto.number, type=dto.type)
    item.github_node_id = dto.github_node_id
    item.type = dto.type
    item.url = dto.url
    item.title = dto.title
    item.body_excerpt = dto.body_excerpt
    item.state = dto.state
    item.is_draft = dto.is_draft
    item.merged_at = dto.merged_at
    item.closed_at = dto.closed_at
    item.labels_json = json.dumps(dto.labels)
    item.assignees_json = json.dumps(dto.assignees)
    item.author_login = dto.author_login
    item.created_at_github = dto.created_at_github
    item.updated_at_github = dto.updated_at_github
    item.last_synced_at = now
    session.add(item)
    return item


def upsert_assignment(
    session: Session,
    *,
    dto: GitHubItemDTO,
    discord_user_id: str,
    discord_display_name: str,
    github_login: str | None,
    source: str,
    expires_at,
) -> Assignment:
    assignment = session.scalar(
        select(Assignment).where(
            Assignment.repo_full_name == dto.repo_full_name,
            Assignment.item_number == dto.number,
            Assignment.source == source,
        )
    )
    now = utcnow()
    if assignment is None:
        assignment = Assignment(
            repo_full_name=dto.repo_full_name,
            item_number=dto.number,
            item_type=dto.type,
            source=source,
            claimed_at=now,
        )
    assignment.item_type = dto.type
    assignment.discord_user_id = discord_user_id
    assignment.discord_display_name = discord_display_name
    assignment.github_login = github_login
    assignment.status = "active"
    assignment.expires_at = expires_at
    assignment.updated_at = now
    session.add(assignment)
    return assignment


def _as_aware(value):
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


def _item_url(repo_full_name: str, number: int, item_type: str) -> str:
    kind = "pull" if item_type == "pr" else "issues"
    return f"https://github.com/{repo_full_name}/{kind}/{number}"
