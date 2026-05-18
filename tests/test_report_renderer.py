from __future__ import annotations

from reviewer_bot.llm.schemas import ReportCounts, ReportItemOutput, ReportOutput
from reviewer_bot.reports.renderer import (
    create_section_embeds,
    create_summary_embed,
    render_markdown,
)


def make_report() -> ReportOutput:
    return ReportOutput(
        range_label="initial -> 2026-05-17",
        summary="summary",
        counts=ReportCounts(issues_total=10, issues_open=5, prs_total=8, prs_open=3),
        items=[
            ReportItemOutput(
                repo="owner/repo",
                number=i,
                type="issue",
                url=f"https://github.com/owner/repo/issues/{i}",
                title=f"item {i}",
                section="Priority Bugs",
                priority="high",
                summary=f"summary {i}",
                suggested_action="review",
            )
            for i in range(1, 8)
        ],
    )


def test_summary_embed_contains_required_title() -> None:
    embed = create_summary_embed(make_report())
    assert embed.title == "LeRobot Community Review Report"
    assert any(field.name == "Range" for field in embed.fields)


def test_section_embeds_limit_top_five() -> None:
    embeds = create_section_embeds(make_report(), "Priority Bugs")
    assert len(embeds) == 5


def test_markdown_contains_required_sections() -> None:
    markdown = render_markdown(make_report())
    assert "# Issues & PRs Report:" in markdown
    assert "## Priority Bugs" in markdown
    assert "## Reproducibility Concerns" in markdown
