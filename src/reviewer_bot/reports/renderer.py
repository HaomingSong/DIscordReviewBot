from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path

import discord

from reviewer_bot.llm.schemas import ReportItemOutput, ReportOutput
from reviewer_bot.reports.sections import SECTION_DISPLAY_NAMES, SELECT_OPTIONS

REPORT_TITLE = "📊 LeRobot Community Review Report"
DEFAULT_REPO = "huggingface/lerobot"
COLOR_PRIORITY_BUGS = 0xEF4444
COLOR_PENDING_EVAL = 0xF59E0B
COLOR_CLEAN = 0x22C55E
REPORT_MARKDOWN_GLOB = "review-report-*.md"
REPORT_MARKDOWN_RE = re.compile(r"^review-report-(?P<timestamp>\d{8}T\d{12,}Z)\.md$")


def create_summary_embed(report: ReportOutput) -> discord.Embed:
    repo = report.repo or _infer_repo(report) or DEFAULT_REPO
    evaluated_count = report.evaluated_open_unassigned_count or len(report.items)
    description = (
        f"Priority snapshot for `{repo}`.\n\n"
        f"**{evaluated_count}** evaluated unassigned open items "
        "are ranked across reviewer categories.\n"
        f"**{report.waiting_llm_eval_count}** open items are still waiting for LLM evaluation.\n\n"
        "Use the menu below to inspect a category, or open the attached Markdown report "
        "for the full ranking."
    )
    embed = discord.Embed(
        title=REPORT_TITLE,
        description=description,
        color=get_report_color(report),
    )
    embed.add_field(name="Range", value=f"`{format_range_label(report.range_label)}`", inline=False)
    embed.add_field(
        name="Issues",
        value=f"**{report.counts.issues_total}** total\n**{report.counts.issues_open}** open",
        inline=True,
    )
    embed.add_field(
        name="PRs",
        value=f"**{report.counts.prs_total}** total\n**{report.counts.prs_open}** open",
        inline=True,
    )
    embed.add_field(
        name="Closed / Merged",
        value=(
            f"**{report.counts.issues_closed or 0}** issues\n"
            f"**{report.counts.prs_closed_or_merged or 0}** PRs"
        ),
        inline=True,
    )
    for section in _reviewer_sections():
        embed.add_field(
            name=SECTION_DISPLAY_NAMES.get(section, section),
            value=format_category_top_item(report, section),
            inline=False,
        )
    embed.set_footer(
        text=f"Last GitHub sync: {format_last_sync(report.last_github_sync)} · "
        "Full report attached as Markdown"
    )
    return embed


def create_section_embeds(report: ReportOutput, section: str) -> list[discord.Embed]:
    if section == "Summary":
        return [create_summary_embed(report)]
    items = report.items_for_section(section)[:5]
    if not items:
        return [
            discord.Embed(
                title=SECTION_DISPLAY_NAMES.get(section, section),
                description="No recommended items in this section.",
                color=get_report_color(report),
            )
        ]
    return [create_report_item_embed(item) for item in items]


def create_report_item_embed(item: ReportItemOutput) -> discord.Embed:
    label = "PR" if item.type == "pr" else "Issue"
    embed = discord.Embed(
        title=f"{label} #{item.number} · {item.title}",
        url=item.url,
        description=item.summary[:4096],
        color=0x5865F2,
    )
    return embed


def truncate_text(text: str | None, max_length: int = 90) -> str:
    if not text:
        return ""
    if len(text) <= max_length:
        return text
    return text[: max_length - 1] + "…"


def format_category_top_item(report: ReportOutput, section: str) -> str:
    items = report.items_for_section(section)
    if not items:
        return "_No evaluated items._"
    item = items[0]
    return (
        f"**{len(items)} evaluated** · "
        f"Top [#{item.number}]({item.url})\n"
        f"{truncate_text(item.title, max_length=90)}"
    )


def get_report_color(report: ReportOutput) -> int:
    if report.items_for_section("Priority Bugs"):
        return COLOR_PRIORITY_BUGS
    if report.waiting_llm_eval_count > 0:
        return COLOR_PENDING_EVAL
    return COLOR_CLEAN


def format_range_label(range_label: str) -> str:
    return (range_label or "unknown").replace(" -> ", " → ")


def format_last_sync(value: str | None) -> str:
    if not value:
        return "not completed yet"
    return value


def _infer_repo(report: ReportOutput) -> str | None:
    if report.items:
        return report.items[0].repo
    return None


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
        if section == "Summary":
            continue
        lines.extend(_render_section(report, section))
    return "\n".join(lines).strip() + "\n"


def write_markdown(
    report: ReportOutput,
    reports_dir: Path,
    *,
    generated_at: datetime,
    max_files: int = 10,
) -> Path:
    reports_dir.mkdir(parents=True, exist_ok=True)
    path = reports_dir / report_markdown_filename(generated_at)
    path.write_text(render_markdown(report), encoding="utf-8")
    prune_markdown_reports(reports_dir, max_files=max_files)
    return path


def report_markdown_filename(generated_at: datetime) -> str:
    timestamp = _format_report_timestamp(generated_at)
    return f"review-report-{timestamp}.md"


def prune_markdown_reports(reports_dir: Path, *, max_files: int) -> list[Path]:
    if max_files < 1:
        max_files = 1
    reports = sorted(
        reports_dir.glob(REPORT_MARKDOWN_GLOB),
        key=_report_file_sort_key,
        reverse=True,
    )
    deleted: list[Path] = []
    for path in reports[max_files:]:
        try:
            path.unlink()
        except FileNotFoundError:
            continue
        deleted.append(path)
    return deleted


def _format_report_timestamp(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    value = value.astimezone(UTC)
    return value.strftime("%Y%m%dT%H%M%S%fZ")


def _report_file_sort_key(path: Path) -> tuple[int, str | int, str]:
    match = REPORT_MARKDOWN_RE.match(path.name)
    if match:
        return (1, match.group("timestamp"), path.name)
    return (0, _safe_mtime_ns(path), path.name)


def _safe_mtime_ns(path: Path) -> int:
    try:
        return path.stat().st_mtime_ns
    except FileNotFoundError:
        return 0


def _render_section(report: ReportOutput, section: str) -> list[str]:
    lines = [f"## {section}", ""]
    items = report.items_for_section(section)
    if not items:
        lines.extend(["No items.", ""])
        return lines
    lines.extend(
        [
            "| Item | Status | Impact | Suggested action |",
            "|---|---|---|---|",
        ]
    )
    for item in items:
        lines.append(
            f"| [{item.type} #{item.number}]({item.url}) | open | "
            f"{_escape_table(item.summary)} | {_escape_table(item.suggested_action)} |"
        )
    lines.append("")
    return lines


def _escape_table(value: str) -> str:
    return value.replace("|", "\\|").replace("\n", " ")


def _reviewer_sections() -> list[str]:
    return [section for section in SELECT_OPTIONS if section != "Summary"]
