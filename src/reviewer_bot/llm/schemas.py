from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

REPORT_SECTIONS = [
    "Priority Bugs",
    "Low-Hanging Fruit PRs",
    "Large-Scope Feature PRs",
    "Benchmark/Eval Cluster",
    "Docs Cleanup",
    "Reproducibility Concerns",
]


class ReportCandidate(BaseModel):
    repo: str
    number: int
    type: Literal["issue", "pr"]
    url: str
    title: str
    body_excerpt: str = ""
    labels: list[str] = Field(default_factory=list)
    comments_excerpt: str = ""
    author_login: str = ""
    updated_at: datetime | None = None


class ReportInput(BaseModel):
    repo: str
    range_start: datetime | None = None
    range_end: datetime
    candidates: list[ReportCandidate]


class ItemEvaluationInput(BaseModel):
    candidate: ReportCandidate
    section_options: list[str] = Field(default_factory=lambda: list(REPORT_SECTIONS))


class ItemEvaluationOutput(BaseModel):
    section: str
    score: int = Field(ge=0, le=1000)
    summary: str
    suggested_action: str = ""


class ReportItemOutput(BaseModel):
    repo: str
    number: int
    type: Literal["issue", "pr"]
    url: str
    title: str
    section: str
    priority: str = ""
    summary: str
    suggested_action: str = ""


class ReportCounts(BaseModel):
    issues_total: int = 0
    issues_open: int = 0
    prs_total: int = 0
    prs_open: int = 0
    issues_closed: int | None = None
    prs_closed_or_merged: int | None = None


class ReportOutput(BaseModel):
    repo: str = ""
    range_label: str
    summary: str
    counts: ReportCounts = Field(default_factory=ReportCounts)
    evaluated_open_unassigned_count: int = 0
    waiting_llm_eval_count: int = 0
    last_github_sync: str | None = None
    section_summaries: dict[str, str] = Field(default_factory=dict)
    items: list[ReportItemOutput] = Field(default_factory=list)

    def items_for_section(self, section: str) -> list[ReportItemOutput]:
        return [item for item in self.items if item.section == section]
