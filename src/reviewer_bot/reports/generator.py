from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from reviewer_bot.db.models import (
    Assignment,
    GitHubItem,
    ItemEvaluation,
    ReportItem,
    ReportRun,
    SyncCursor,
    utcnow,
)
from reviewer_bot.llm.schemas import (
    REPORT_SECTIONS,
    ReportCandidate,
    ReportCounts,
    ReportInput,
    ReportItemOutput,
    ReportOutput,
)
from reviewer_bot.reports.renderer import write_markdown


class LLMReportProtocol(Protocol):
    async def generate_review_report(self, report_input: ReportInput) -> ReportOutput: ...


@dataclass(frozen=True)
class ReportGenerationResult:
    report_run: ReportRun
    report: ReportOutput
    markdown_path: Path


class ReportService:
    def __init__(
        self,
        *,
        llm: LLMReportProtocol,
        reports_dir: Path,
        max_markdown_files: int = 10,
    ) -> None:
        self.llm = llm
        self.reports_dir = reports_dir
        self.max_markdown_files = max_markdown_files

    def latest_report_run(self, session: Session, *, repo: str) -> ReportRun | None:
        return session.scalar(
            select(ReportRun)
            .where(ReportRun.repo_full_name == repo, ReportRun.status == "completed")
            .order_by(desc(ReportRun.completed_at))
        )

    def last_successful_report_at(self, session: Session, *, repo: str) -> datetime | None:
        cursor = session.scalar(
            select(SyncCursor).where(
                SyncCursor.repo_full_name == repo,
                SyncCursor.cursor_name == "last_successful_report_at",
            )
        )
        if cursor is None or not cursor.cursor_value:
            return None
        return datetime.fromisoformat(cursor.cursor_value)

    async def refresh_from_cached_candidates(
        self,
        session: Session,
        *,
        repo: str,
        range_start: datetime | None = None,
        range_end: datetime | None = None,
    ) -> ReportGenerationResult:
        return self.refresh_from_evaluations(
            session,
            repo=repo,
            range_start=range_start,
            range_end=range_end,
        )

    def refresh_from_evaluations(
        self,
        session: Session,
        *,
        repo: str,
        range_start: datetime | None = None,
        range_end: datetime | None = None,
    ) -> ReportGenerationResult:
        range_end = range_end or utcnow()
        report = self.build_cached_report(
            session,
            repo=repo,
            range_start=range_start,
            range_end=range_end,
        )

        run = ReportRun(
            repo_full_name=repo,
            range_start=range_start,
            range_end=range_end,
            status="generated",
            summary_json=report.model_dump_json(),
        )
        session.add(run)
        session.flush()
        markdown_path = write_markdown(
            report,
            self.reports_dir,
            generated_at=range_end,
            max_files=self.max_markdown_files,
        )
        run.markdown_path = str(markdown_path)
        for item in report.items:
            session.add(
                ReportItem(
                    report_run_id=run.id,
                    repo_full_name=item.repo,
                    item_number=item.number,
                    item_type=item.type,
                    section=item.section,
                    priority=item.priority,
                    summary=item.summary,
                    suggested_action=item.suggested_action,
                    url=item.url,
                )
            )
        session.commit()
        return ReportGenerationResult(report_run=run, report=report, markdown_path=markdown_path)

    def build_cached_report(
        self,
        session: Session,
        *,
        repo: str,
        range_start: datetime | None = None,
        range_end: datetime | None = None,
    ) -> ReportOutput:
        range_end = range_end or utcnow()
        label = _range_label(range_start, range_end)
        counts = self._load_counts(session, repo=repo)
        assigned = self._active_assigned_items(session, repo=repo)
        rows = self._load_completed_evaluations(session, repo=repo)
        items: list[ReportItemOutput] = []
        pending_unassigned = 0
        for item, evaluation in rows:
            if (item.repo_full_name, item.number) in assigned:
                continue
            assignees = json.loads(item.assignees_json or "[]")
            if assignees:
                continue
            if item.type == "pr" and item.is_draft:
                continue
            items.append(
                ReportItemOutput(
                    repo=item.repo_full_name,
                    number=item.number,
                    type=item.type,  # type: ignore[arg-type]
                    url=item.url,
                    title=item.title,
                    section=evaluation.section,
                    priority=str(evaluation.score),
                    summary=evaluation.summary,
                    suggested_action=evaluation.suggested_action,
                )
            )
        evaluated_keys = {(item.repo, item.number) for item in items}
        for item in self._load_open_items(session, repo=repo):
            if (item.repo_full_name, item.number) in assigned:
                continue
            if json.loads(item.assignees_json or "[]"):
                continue
            if item.type == "pr" and item.is_draft:
                continue
            if (item.repo_full_name, item.number) not in evaluated_keys:
                pending_unassigned += 1

        items.sort(key=lambda item: (_section_index(item.section), -int(item.priority)))
        section_summaries = _section_summaries(items)
        last_sync_at = self._cursor_value(session, repo=repo, cursor_name="last_github_sync_at")
        summary = _report_summary(
            repo=repo,
            counts=counts,
            recommended_count=len(items),
            pending_unassigned=pending_unassigned,
            last_sync_at=last_sync_at,
        )
        return ReportOutput(
            repo=repo,
            range_label=label,
            summary=summary,
            counts=counts,
            evaluated_open_unassigned_count=len(items),
            waiting_llm_eval_count=pending_unassigned,
            last_github_sync=last_sync_at,
            section_summaries=section_summaries,
            items=items,
        )

    def mark_delivered(
        self,
        session: Session,
        *,
        report_run_id: int,
        discord_channel_id: str | None = None,
        discord_message_id: str | None = None,
        attachment_url: str | None = None,
    ) -> None:
        run = session.get(ReportRun, report_run_id)
        if run is None:
            raise ValueError(f"Unknown report run: {report_run_id}")
        run.status = "completed"
        run.discord_channel_id = discord_channel_id
        run.discord_message_id = discord_message_id
        run.attachment_url = attachment_url
        run.completed_at = utcnow()
        if run.range_end is not None:
            self._update_cursor(
                session,
                repo=run.repo_full_name,
                cursor_name="last_successful_report_at",
                value=run.range_end.isoformat(),
            )
        session.add(run)
        session.commit()

    def load_report_output(self, report_run: ReportRun) -> ReportOutput:
        return ReportOutput.model_validate_json(report_run.summary_json)

    def _load_unassigned_candidates(self, session: Session, *, repo: str) -> list[ReportCandidate]:
        items = session.scalars(
            select(GitHubItem).where(
                GitHubItem.repo_full_name == repo,
                GitHubItem.state == "open",
            )
        )
        assigned = self._active_assigned_items(session, repo=repo)
        candidates: list[ReportCandidate] = []
        for item in items:
            assignees = json.loads(item.assignees_json or "[]")
            if assignees:
                continue
            if item.type == "pr" and item.is_draft:
                continue
            if (item.repo_full_name, item.number) in assigned:
                continue
            candidates.append(
                ReportCandidate(
                    repo=item.repo_full_name,
                    number=item.number,
                    type=item.type,  # type: ignore[arg-type]
                    url=item.url,
                    title=item.title,
                    body_excerpt=item.body_excerpt,
                    labels=json.loads(item.labels_json or "[]"),
                    author_login=item.author_login,
                    updated_at=item.updated_at_github,
                )
            )
        return candidates

    @staticmethod
    def _active_assigned_items(session: Session, *, repo: str) -> set[tuple[str, int]]:
        now = utcnow()
        rows = session.scalars(
            select(Assignment).where(
                Assignment.repo_full_name == repo,
                Assignment.status == "active",
            )
        )
        claimed: set[tuple[str, int]] = set()
        for row in rows:
            expires_at = row.expires_at
            if expires_at is not None:
                if expires_at.tzinfo is None:
                    expires_at = expires_at.replace(tzinfo=UTC)
                if expires_at <= now:
                    continue
            claimed.add((row.repo_full_name, row.item_number))
        return claimed

    @staticmethod
    def _load_open_items(session: Session, *, repo: str) -> list[GitHubItem]:
        return list(
            session.scalars(
                select(GitHubItem).where(
                    GitHubItem.repo_full_name == repo,
                    GitHubItem.state == "open",
                )
            )
        )

    @staticmethod
    def _load_completed_evaluations(
        session: Session, *, repo: str
    ) -> list[tuple[GitHubItem, ItemEvaluation]]:
        rows = session.execute(
            select(GitHubItem, ItemEvaluation)
            .join(
                ItemEvaluation,
                (ItemEvaluation.repo_full_name == GitHubItem.repo_full_name)
                & (ItemEvaluation.item_number == GitHubItem.number),
            )
            .where(
                GitHubItem.repo_full_name == repo,
                GitHubItem.state == "open",
                ItemEvaluation.status == "completed",
            )
        )
        return list(rows.tuples())

    def _load_counts(self, session: Session, *, repo: str) -> ReportCounts:
        open_items = self._load_open_items(session, repo=repo)
        issues_open = sum(1 for item in open_items if item.type == "issue")
        prs_open = sum(1 for item in open_items if item.type == "pr")
        issues_closed = _parse_int(
            self._cursor_value(session, repo=repo, cursor_name="issues_closed_count")
        )
        prs_closed = _parse_int(
            self._cursor_value(session, repo=repo, cursor_name="prs_closed_or_merged_count")
        )
        return ReportCounts(
            issues_total=issues_open + (issues_closed or 0),
            issues_open=issues_open,
            prs_total=prs_open + (prs_closed or 0),
            prs_open=prs_open,
            issues_closed=issues_closed,
            prs_closed_or_merged=prs_closed,
        )

    @staticmethod
    def _cursor_value(session: Session, *, repo: str, cursor_name: str) -> str | None:
        cursor = session.scalar(
            select(SyncCursor).where(
                SyncCursor.repo_full_name == repo,
                SyncCursor.cursor_name == cursor_name,
            )
        )
        return cursor.cursor_value if cursor else None

    @staticmethod
    def _update_cursor(session: Session, *, repo: str, cursor_name: str, value: str) -> None:
        cursor = session.scalar(
            select(SyncCursor).where(
                SyncCursor.repo_full_name == repo,
                SyncCursor.cursor_name == cursor_name,
            )
        )
        if cursor is None:
            cursor = SyncCursor(repo_full_name=repo, cursor_name=cursor_name)
        cursor.cursor_value = value
        cursor.updated_at = utcnow()
        session.add(cursor)


def _empty_report(*, repo: str, range_start: datetime | None, range_end: datetime) -> ReportOutput:
    label = _range_label(range_start, range_end)
    return ReportOutput(
        repo=repo,
        range_label=label,
        summary=f"No unassigned open issues or PRs were found for {repo}.",
        counts=ReportCounts(),
        evaluated_open_unassigned_count=0,
        waiting_llm_eval_count=0,
        last_github_sync=None,
        section_summaries={},
        items=[],
    )


def _section_summaries(items: list[ReportItemOutput]) -> dict[str, str]:
    summaries: dict[str, str] = {}
    for section in REPORT_SECTIONS:
        section_items = [item for item in items if item.section == section]
        if not section_items:
            summaries[section] = "No evaluated unassigned items."
            continue
        top = section_items[0]
        summaries[section] = (
            f"{len(section_items)} evaluated item(s). Top: #{top.number} "
            f"(score {top.priority}) - {top.title[:120]}"
        )
    return summaries


def _section_index(section: str) -> int:
    try:
        return REPORT_SECTIONS.index(section)
    except ValueError:
        return len(REPORT_SECTIONS)


def _report_summary(
    *,
    repo: str,
    counts: ReportCounts,
    recommended_count: int,
    pending_unassigned: int,
    last_sync_at: str | None,
) -> str:
    if recommended_count == 0:
        return (
            f"Cached report for {repo}. No evaluated unassigned open items are ready yet. "
            f"{pending_unassigned} unassigned open item(s) are still waiting for LLM evaluation. "
            f"Last GitHub sync: {last_sync_at or 'not completed yet'}."
        )
    return (
        f"Cached report for {repo}. {recommended_count} evaluated unassigned open item(s) "
        f"are sorted across reviewer categories. {pending_unassigned} unassigned open item(s) "
        f"are still waiting for LLM evaluation. Open cache: {counts.issues_open} issues and "
        f"{counts.prs_open} PRs. Last GitHub sync: {last_sync_at or 'not completed yet'}."
    )


def _parse_int(value: str | None) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except ValueError:
        return None


def _range_label(range_start: datetime | None, range_end: datetime) -> str:
    start = range_start.astimezone(UTC).date().isoformat() if range_start else "initial"
    end = range_end.astimezone(UTC).date().isoformat()
    return f"{start} -> {end}"
