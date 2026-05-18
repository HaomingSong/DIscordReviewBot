from __future__ import annotations

import hashlib
import json
import logging
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.orm import Session

from reviewer_bot.db.models import GitHubItem, ItemEvaluation, utcnow
from reviewer_bot.llm.schemas import (
    REPORT_SECTIONS,
    ItemEvaluationInput,
    ItemEvaluationOutput,
    ReportCandidate,
)

logger = logging.getLogger(__name__)


class ItemEvaluationLLMProtocol(Protocol):
    async def evaluate_item(
        self, evaluation_input: ItemEvaluationInput
    ) -> ItemEvaluationOutput: ...


class ItemEvaluationService:
    def __init__(self, *, llm: ItemEvaluationLLMProtocol, max_attempts: int = 3) -> None:
        self.llm = llm
        self.max_attempts = max_attempts

    def enqueue_item(self, session: Session, item: GitHubItem) -> ItemEvaluation:
        content_hash = item_content_hash(item)
        evaluation = session.scalar(
            select(ItemEvaluation).where(
                ItemEvaluation.repo_full_name == item.repo_full_name,
                ItemEvaluation.item_number == item.number,
            )
        )
        now = utcnow()
        if evaluation is None:
            evaluation = ItemEvaluation(
                repo_full_name=item.repo_full_name,
                item_number=item.number,
                item_type=item.type,
                created_at=now,
            )
        if evaluation.content_hash != content_hash or evaluation.status in {
            "",
            "failed",
            "processing",
        }:
            evaluation.status = "pending"
            evaluation.content_hash = content_hash
            evaluation.error = ""
            evaluation.started_at = None
            evaluation.completed_at = None
        evaluation.item_type = item.type
        evaluation.updated_at = now
        session.add(evaluation)
        return evaluation

    def reset_interrupted_jobs(self, session: Session) -> int:
        rows = list(
            session.scalars(select(ItemEvaluation).where(ItemEvaluation.status == "processing"))
        )
        for row in rows:
            row.status = "pending"
            row.started_at = None
            row.updated_at = utcnow()
            session.add(row)
        session.commit()
        return len(rows)

    def enqueue_missing_open_items(self, session: Session, *, repo: str) -> int:
        items = session.scalars(
            select(GitHubItem).where(
                GitHubItem.repo_full_name == repo,
                GitHubItem.state == "open",
            )
        )
        enqueued = 0
        for item in items:
            existing = session.scalar(
                select(ItemEvaluation).where(
                    ItemEvaluation.repo_full_name == item.repo_full_name,
                    ItemEvaluation.item_number == item.number,
                )
            )
            if existing is None:
                self.enqueue_item(session, item)
                enqueued += 1
        session.commit()
        return enqueued

    async def process_next_pending(self, session: Session) -> bool:
        evaluation = session.scalar(
            select(ItemEvaluation)
            .where(
                ItemEvaluation.status == "pending",
                ItemEvaluation.attempts < self.max_attempts,
            )
            .order_by(ItemEvaluation.created_at, ItemEvaluation.id)
        )
        if evaluation is None:
            return False

        item = session.scalar(
            select(GitHubItem).where(
                GitHubItem.repo_full_name == evaluation.repo_full_name,
                GitHubItem.number == evaluation.item_number,
            )
        )
        if item is None or item.state != "open":
            evaluation.status = "skipped"
            evaluation.updated_at = utcnow()
            session.add(evaluation)
            session.commit()
            return True

        now = utcnow()
        evaluation.status = "processing"
        evaluation.attempts += 1
        evaluation.started_at = now
        evaluation.updated_at = now
        session.add(evaluation)
        session.commit()

        try:
            output = await self.llm.evaluate_item(
                ItemEvaluationInput(candidate=github_item_to_candidate(item))
            )
        except Exception as exc:
            logger.exception(
                "LLM item evaluation failed for %s#%s",
                evaluation.repo_full_name,
                evaluation.item_number,
            )
            self._mark_failed(session, evaluation.id, str(exc))
            return True

        self._mark_completed(session, evaluation.id, output)
        return True

    @staticmethod
    def _mark_failed(session: Session, evaluation_id: int, error: str) -> None:
        evaluation = session.get(ItemEvaluation, evaluation_id)
        if evaluation is None:
            return
        evaluation.status = "failed"
        evaluation.error = error[:4000]
        evaluation.updated_at = utcnow()
        session.add(evaluation)
        session.commit()

    @staticmethod
    def _mark_completed(
        session: Session,
        evaluation_id: int,
        output: ItemEvaluationOutput,
    ) -> None:
        evaluation = session.get(ItemEvaluation, evaluation_id)
        if evaluation is None:
            return
        section = output.section if output.section in REPORT_SECTIONS else "Priority Bugs"
        evaluation.status = "completed"
        evaluation.section = section
        evaluation.score = max(0, min(1000, output.score))
        evaluation.summary = output.summary
        evaluation.suggested_action = output.suggested_action
        evaluation.error = ""
        evaluation.completed_at = utcnow()
        evaluation.updated_at = evaluation.completed_at
        session.add(evaluation)
        session.commit()


def github_item_to_candidate(item: GitHubItem) -> ReportCandidate:
    return ReportCandidate(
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


def item_content_hash(item: GitHubItem) -> str:
    payload = {
        "title": item.title,
        "body_excerpt": item.body_excerpt,
        "labels_json": item.labels_json,
        "state": item.state,
        "updated_at_github": item.updated_at_github.isoformat() if item.updated_at_github else None,
    }
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, ensure_ascii=True).encode("utf-8")
    ).hexdigest()
