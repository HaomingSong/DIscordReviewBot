from __future__ import annotations

from reviewer_bot.discord.views import ReportSectionView
from reviewer_bot.llm.schemas import ReportOutput


def test_report_section_menu_includes_summary_and_excludes_markdown_attachment() -> None:
    view = ReportSectionView(
        report_run_id=1,
        report=ReportOutput(range_label="initial -> now", summary="summary"),
    )
    select = view.children[0]
    labels = [option.label for option in select.options]
    values = [option.value for option in select.options]

    assert "Summary" in labels
    assert "Full Markdown Report" not in labels
    assert "Full Markdown Report" not in values
    assert "Benchmark / Eval" in labels
