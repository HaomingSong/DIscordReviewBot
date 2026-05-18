from __future__ import annotations

from datetime import timedelta
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from reviewer_bot.db.models import Assignment, GitHubItem, ItemEvaluation, SyncCursor, utcnow
from reviewer_bot.llm.schemas import ReportOutput
from reviewer_bot.reports.generator import ReportService


class FakeLLM:
    async def generate_review_report(self, report_input):
        return ReportOutput(
            range_label="initial -> now",
            summary="ok",
            items=[],
        )


async def test_report_cursor_advances_only_after_delivery(session: Session, tmp_path: Path) -> None:
    session.add(
        GitHubItem(
            repo_full_name="owner/repo",
            number=1,
            type="issue",
            title="Bug",
            state="open",
            assignees_json="[]",
        )
    )
    session.add(
        ItemEvaluation(
            repo_full_name="owner/repo",
            item_number=1,
            item_type="issue",
            status="completed",
            section="Priority Bugs",
            score=900,
            summary="Bug summary",
            suggested_action="review",
        )
    )
    session.commit()
    service = ReportService(llm=FakeLLM(), reports_dir=tmp_path)
    result = await service.refresh_from_cached_candidates(session, repo="owner/repo")
    assert session.scalar(select(SyncCursor)) is None
    service.mark_delivered(session, report_run_id=result.report_run.id)
    assert session.scalar(select(SyncCursor)) is not None


async def test_report_candidates_exclude_soft_claims(session: Session, tmp_path: Path) -> None:
    session.add(
        GitHubItem(
            repo_full_name="owner/repo",
            number=1,
            type="issue",
            title="Bug",
            state="open",
            assignees_json="[]",
        )
    )
    session.add(
        Assignment(
            repo_full_name="owner/repo",
            item_number=1,
            item_type="issue",
            discord_user_id="1",
            discord_display_name="Alice",
            source="discord_soft_claim",
            status="active",
            expires_at=utcnow() + timedelta(days=1),
        )
    )
    session.commit()
    service = ReportService(llm=FakeLLM(), reports_dir=tmp_path)
    result = await service.refresh_from_cached_candidates(session, repo="owner/repo")
    assert result.report.items == []
