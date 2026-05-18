from __future__ import annotations

from datetime import UTC, datetime, timedelta

from reviewer_bot.llm.schemas import ReportCounts, ReportItemOutput, ReportOutput
from reviewer_bot.reports.renderer import (
    create_section_embeds,
    create_summary_embed,
    prune_markdown_reports,
    render_markdown,
    report_markdown_filename,
    write_markdown,
)


def make_report() -> ReportOutput:
    return ReportOutput(
        repo="owner/repo",
        range_label="initial -> 2026-05-17",
        summary="summary",
        counts=ReportCounts(
            issues_total=10,
            issues_open=5,
            prs_total=8,
            prs_open=3,
            issues_closed=5,
            prs_closed_or_merged=5,
        ),
        waiting_llm_eval_count=2,
        last_github_sync="2026-05-17T18:06:00+00:00",
        items=[
            ReportItemOutput(
                repo="owner/repo",
                number=i,
                type="issue",
                url=f"https://github.com/owner/repo/issues/{i}",
                title=f"item {i}" + (" with a very long title" * 10),
                section="Priority Bugs",
                priority=str(1000 - i),
                summary=f"summary {i}",
                suggested_action="review",
            )
            for i in range(1, 8)
        ],
    )


def test_summary_embed_contains_required_title() -> None:
    embed = create_summary_embed(make_report())
    assert embed.title == "📊 LeRobot Community Review Report"
    assert "Priority snapshot for `owner/repo`" in embed.description
    assert any(field.name == "Range" for field in embed.fields)
    assert any(field.name == "🐛 Priority Bugs" for field in embed.fields)
    priority_field = next(field for field in embed.fields if field.name == "🐛 Priority Bugs")
    assert "**7 evaluated**" in priority_field.value
    assert "Top [#1](https://github.com/owner/repo/issues/1)" in priority_field.value
    assert "score" not in priority_field.value
    assert len(priority_field.value) < 220
    assert embed.footer.text is not None
    assert "Full report attached as Markdown" in embed.footer.text


def test_section_embeds_limit_top_five() -> None:
    embeds = create_section_embeds(make_report(), "Priority Bugs")
    assert len(embeds) == 5
    assert embeds[0].title is not None
    assert embeds[0].title.startswith("Issue #1 · item 1")
    assert "\n" not in embeds[0].title


def test_section_embeds_can_return_to_summary() -> None:
    embeds = create_section_embeds(make_report(), "Summary")
    assert len(embeds) == 1
    assert embeds[0].title == "📊 LeRobot Community Review Report"


def test_markdown_contains_required_sections() -> None:
    markdown = render_markdown(make_report())
    assert "# Issues & PRs Report:" in markdown
    assert "## Priority Bugs" in markdown
    assert "## Reproducibility Concerns" in markdown
    assert "| Item | Status | Impact | Suggested action |" in markdown
    assert "| Item | Priority |" not in markdown
    assert "999" not in markdown


def test_report_markdown_filename_uses_utc_timestamp() -> None:
    filename = report_markdown_filename(datetime(2026, 5, 18, 2, 15, 30, 123456, tzinfo=UTC))

    assert filename == "review-report-20260518T021530123456Z.md"


def test_write_markdown_prunes_old_reports(tmp_path) -> None:
    start = datetime(2026, 5, 18, 2, 15, 30, tzinfo=UTC)
    paths = [
        write_markdown(
            make_report(), tmp_path, generated_at=start + timedelta(seconds=index), max_files=2
        )
        for index in range(3)
    ]

    remaining = sorted(path.name for path in tmp_path.glob("review-report-*.md"))

    assert not paths[0].exists()
    assert paths[1].exists()
    assert paths[2].exists()
    assert remaining == [paths[1].name, paths[2].name]


def test_prune_markdown_reports_keeps_at_least_one_file(tmp_path) -> None:
    path = write_markdown(
        make_report(),
        tmp_path,
        generated_at=datetime(2026, 5, 18, 2, 15, 30, tzinfo=UTC),
        max_files=1,
    )

    prune_markdown_reports(tmp_path, max_files=0)

    assert path.exists()


def test_prune_markdown_reports_prefers_filename_timestamp_over_mtime(tmp_path) -> None:
    newer = write_markdown(
        make_report(),
        tmp_path,
        generated_at=datetime(2026, 5, 18, 2, 15, 31, tzinfo=UTC),
        max_files=10,
    )
    older = write_markdown(
        make_report(),
        tmp_path,
        generated_at=datetime(2026, 5, 18, 2, 15, 30, tzinfo=UTC),
        max_files=10,
    )

    prune_markdown_reports(tmp_path, max_files=1)

    assert newer.exists()
    assert not older.exists()
