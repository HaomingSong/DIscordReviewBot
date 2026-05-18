from __future__ import annotations

from pathlib import Path

import discord

from reviewer_bot.llm.schemas import ReportItemOutput, ReportOutput
from reviewer_bot.reports.sections import SECTION_SUMMARIES, SELECT_OPTIONS

REPORT_TITLE = "LeRobot Community Review Report"


def create_summary_embed(report: ReportOutput) -> discord.Embed:
    embed = discord.Embed(title=REPORT_TITLE, description=report.summary[:4096])
    embed.add_field(name="Range", value=report.range_label or "unknown", inline=False)
    embed.add_field(
        name="Issues",
        value=f"{report.counts.issues_total} total / {report.counts.issues_open} open",
        inline=True,
    )
    embed.add_field(
        name="PRs",
        value=f"{report.counts.prs_total} total / {report.counts.prs_open} open",
        inline=True,
    )
    if report.counts.issues_closed is not None or report.counts.prs_closed_or_merged is not None:
        embed.add_field(
            name="Closed / Merged",
            value=(
                f"{report.counts.issues_closed or 0} closed issues / "
                f"{report.counts.prs_closed_or_merged or 0} PRs closed or merged"
            ),
            inline=False,
        )
    for section, fallback in SECTION_SUMMARIES.items():
        embed.add_field(
            name=section,
            value=report.section_summaries.get(section, fallback),
            inline=False,
        )
    return embed


def create_section_embeds(report: ReportOutput, section: str) -> list[discord.Embed]:
    if section == "Summary":
        return [create_summary_embed(report)]
    if section == "Full Markdown Report":
        return [
            discord.Embed(
                title="Full Markdown Report",
                description=(
                    "Open the attached Markdown report on the original message for "
                    "full tables and details."
                ),
            )
        ]
    items = report.items_for_section(section)[:5]
    if not items:
        return [discord.Embed(title=section, description="No recommended items in this section.")]
    return [_item_embed(item) for item in items]


def _item_embed(item: ReportItemOutput) -> discord.Embed:
    label = "PR" if item.type == "pr" else "Issue"
    embed = discord.Embed(
        title=f"{label} #{item.number}",
        url=item.url,
        description=item.summary[:4096],
    )
    return embed


def render_markdown(report: ReportOutput) -> str:
    lines = [
        f"# Issues & PRs Report: {report.range_label}",
        "",
        "## Summary",
        "",
        report.summary,
        "",
        f"- Issues: {report.counts.issues_total} total / {report.counts.issues_open} open",
        f"- PRs: {report.counts.prs_total} total / {report.counts.prs_open} open",
        "",
    ]
    for section in SELECT_OPTIONS:
        if section in {"Summary", "Full Markdown Report"}:
            continue
        lines.extend(_render_section(report, section))
    return "\n".join(lines).strip() + "\n"


def write_markdown(report: ReportOutput, reports_dir: Path, *, report_id: int | str) -> Path:
    reports_dir.mkdir(parents=True, exist_ok=True)
    path = reports_dir / f"review-report-{report_id}.md"
    path.write_text(render_markdown(report), encoding="utf-8")
    return path


def _render_section(report: ReportOutput, section: str) -> list[str]:
    lines = [f"## {section}", ""]
    items = report.items_for_section(section)
    if not items:
        lines.extend(["No items.", ""])
        return lines
    lines.extend(
        [
            "| Item | Priority | Status | Impact | Suggested action |",
            "|---|---|---|---|---|",
        ]
    )
    for item in items:
        lines.append(
            f"| [{item.type} #{item.number}]({item.url}) | {item.priority} | open | "
            f"{_escape_table(item.summary)} | {_escape_table(item.suggested_action)} |"
        )
    lines.append("")
    return lines


def _escape_table(value: str) -> str:
    return value.replace("|", "\\|").replace("\n", " ")
