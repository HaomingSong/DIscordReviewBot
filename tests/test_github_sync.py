from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from reviewer_bot.db.models import Assignment, GitHubItem, SyncCursor, User
from reviewer_bot.github.client import GitHubItemDTO
from reviewer_bot.github.sync import GitHubSyncService


class FakeSyncGitHub:
    async def list_open_items_page(
        self, repo_full_name: str, *, page: int, per_page: int = 100
    ) -> list[GitHubItemDTO]:
        if page > 1:
            return []
        return [
            GitHubItemDTO(
                repo_full_name=repo_full_name,
                number=123,
                type="issue",
                url=f"https://github.com/{repo_full_name}/issues/123",
                title="Assigned item",
                body_excerpt="body",
                state="open",
                is_draft=False,
                merged_at=None,
                closed_at=None,
                labels=[],
                assignees=["alice"],
                author_login="author",
                github_node_id="node",
                created_at_github=datetime.now(UTC),
                updated_at_github=datetime.now(UTC),
            )
        ]

    async def search_count(self, query: str) -> int:
        return 7


async def test_sync_repo_updates_items_assignments_and_cursor(session: Session) -> None:
    session.add(User(discord_user_id="1", discord_display_name="Alice", github_login="alice"))
    session.commit()
    service = GitHubSyncService(github=FakeSyncGitHub())
    count = await service.sync_repo(session, repo="owner/repo")
    assert count == 1
    assert session.scalar(select(GitHubItem).where(GitHubItem.number == 123)) is not None
    assignment = session.scalar(select(Assignment).where(Assignment.github_login == "alice"))
    assert assignment is not None
    assert assignment.discord_user_id == "1"
    assert assignment.source == "github:alice"
    assert session.scalar(select(SyncCursor).where(SyncCursor.cursor_name == "last_github_sync_at"))
