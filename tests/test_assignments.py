from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime

import pytest
from sqlalchemy.orm import Session

from reviewer_bot.assignments.detector import detect_soft_claim
from reviewer_bot.assignments.service import (
    AssignmentService,
    ItemAlreadyAssigned,
    ItemUnavailable,
    UserNotLinked,
)
from reviewer_bot.db.models import Assignment, GitHubItem, User
from reviewer_bot.github.client import GitHubItemDTO


class FakeGitHub:
    def __init__(self, item: GitHubItemDTO) -> None:
        self.item = item
        self.added = []
        self.fetch_calls = 0

    async def fetch_item(self, repo_full_name: str, number: int, item_type: str | None = None):
        self.fetch_calls += 1
        assert repo_full_name == self.item.repo_full_name
        assert number == self.item.number
        if self.added and self.added[0] not in self.item.assignees:
            self.item = replace(self.item, assignees=[*self.item.assignees, self.added[0]])
        return self.item

    async def check_assignable(self, repo_full_name: str, login: str) -> bool:
        return True

    async def add_assignee(self, repo_full_name: str, number: int, login: str) -> None:
        self.added.append(login)


def make_item(*, assignees: list[str] | None = None) -> GitHubItemDTO:
    return GitHubItemDTO(
        repo_full_name="owner/repo",
        number=123,
        type="issue",
        url="https://github.com/owner/repo/issues/123",
        title="Bug",
        body_excerpt="body",
        state="open",
        is_draft=False,
        merged_at=None,
        closed_at=None,
        labels=[],
        assignees=assignees or [],
        author_login="author",
        github_node_id="node",
        created_at_github=datetime.now(UTC),
        updated_at_github=datetime.now(UTC),
    )


def add_cached_item(session: Session) -> None:
    session.add(
        GitHubItem(
            repo_full_name="owner/repo",
            number=123,
            type="issue",
            url="https://github.com/owner/repo/issues/123",
            title="Bug",
            state="open",
        )
    )
    session.commit()


async def test_assign_requires_linked_github_user(session: Session) -> None:
    service = AssignmentService(
        github=FakeGitHub(make_item()),
        configured_repos=["owner/repo"],
        default_repo="owner/repo",
    )
    with pytest.raises(UserNotLinked):
        await service.assign(
            session,
            discord_user_id="1",
            discord_display_name="Alice",
            item="#123",
        )
    assert session.query(Assignment).count() == 0


async def test_assign_adds_local_assignment_with_linked_github_login(session: Session) -> None:
    session.add(User(discord_user_id="1", discord_display_name="Alice", github_login="alice"))
    session.commit()
    add_cached_item(session)
    fake = FakeGitHub(make_item())
    service = AssignmentService(
        github=fake,
        configured_repos=["owner/repo"],
        default_repo="owner/repo",
    )
    result = await service.assign(
        session,
        discord_user_id="1",
        discord_display_name="Alice",
        item="#123",
    )
    assert result.github_login == "alice"
    assert fake.added == []
    assignments = service.list_active_assignments(session)
    assert len(assignments) == 1
    assert assignments[0].github_login == "alice"
    assert assignments[0].source == "discord_manual"


async def test_assign_rejects_other_local_assignment(session: Session) -> None:
    session.add(User(discord_user_id="1", discord_display_name="Alice", github_login="alice"))
    session.add(
        Assignment(
            repo_full_name="owner/repo",
            item_number=123,
            item_type="issue",
            discord_user_id="2",
            discord_display_name="Bob",
            source="discord_manual",
            status="active",
        )
    )
    session.commit()
    add_cached_item(session)
    service = AssignmentService(
        github=FakeGitHub(make_item()),
        configured_repos=["owner/repo"],
        default_repo="owner/repo",
    )
    with pytest.raises(ItemAlreadyAssigned):
        await service.assign(
            session,
            discord_user_id="1",
            discord_display_name="Alice",
            item="#123",
        )


async def test_assign_rejects_cache_miss_without_fetching_github(session: Session) -> None:
    session.add(User(discord_user_id="1", discord_display_name="Alice", github_login="alice"))
    session.commit()
    fake = FakeGitHub(make_item())
    service = AssignmentService(
        github=fake,
        configured_repos=["owner/repo"],
        default_repo="owner/repo",
    )
    with pytest.raises(ItemUnavailable, match="local open issue/PR cache"):
        await service.assign(
            session,
            discord_user_id="1",
            discord_display_name="Alice",
            item="#123",
        )
    assert session.query(Assignment).count() == 0
    assert fake.fetch_calls == 0


def test_soft_claim_detector_high_confidence() -> None:
    detection = detect_soft_claim("我来处理 #123")
    assert detection is not None
    assert detection.refs[0].number == 123


def test_soft_claim_detector_low_confidence_ignored() -> None:
    assert detect_soft_claim("did you see #123?") is None


def test_create_soft_claim(session: Session) -> None:
    service = AssignmentService(
        github=FakeGitHub(make_item()),
        configured_repos=["owner/repo"],
        default_repo="owner/repo",
    )
    service.create_soft_claim(
        session,
        repo_full_name="owner/repo",
        item_number=123,
        item_type="issue",
        discord_user_id="1",
        discord_display_name="Alice",
    )
    row = session.query(Assignment).one()
    assert row.source == "discord_soft_claim"
    assert row.status == "active"
