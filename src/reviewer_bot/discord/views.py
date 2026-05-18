from __future__ import annotations

import discord

from reviewer_bot.llm.schemas import ReportOutput
from reviewer_bot.reports.renderer import create_section_embeds
from reviewer_bot.reports.sections import SECTION_SELECT_LABELS, SELECT_OPTIONS
from reviewer_bot.safe_discord import safe_interaction_edit_message


class ReportSectionSelect(discord.ui.Select):
    def __init__(self, *, report_run_id: int, report: ReportOutput) -> None:
        self.report = report
        options = [
            discord.SelectOption(label=SECTION_SELECT_LABELS.get(option, option), value=option)
            for option in SELECT_OPTIONS
        ]
        super().__init__(
            custom_id=f"report-section:{report_run_id}",
            placeholder="Select reviewer category...",
            min_values=1,
            max_values=1,
            options=options,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        selected = self.values[0]
        await safe_interaction_edit_message(
            interaction,
            embeds=create_section_embeds(self.report, selected),
            view=self.view,
        )


class ReportSectionView(discord.ui.View):
    def __init__(self, *, report_run_id: int, report: ReportOutput) -> None:
        super().__init__(timeout=None)
        self.add_item(ReportSectionSelect(report_run_id=report_run_id, report=report))
