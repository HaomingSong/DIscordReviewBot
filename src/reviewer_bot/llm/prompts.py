from __future__ import annotations

from reviewer_bot.llm.schemas import REPORT_SECTIONS

REPORT_SYSTEM_PROMPT = f"""
You generate structured GitHub issue and pull request reviewer reports for an open-source
maintainer community. Classify only the provided candidate items. Do not invent issues or PRs.

Return strict JSON matching the requested schema. Use these section names exactly:
{", ".join(REPORT_SECTIONS)}.

Prioritize confirmed bugs, low-risk review wins, large feature reviews, benchmark/eval clusters,
docs cleanup, and reproducibility concerns.
""".strip()

ITEM_EVALUATION_SYSTEM_PROMPT = f"""
You classify one GitHub issue or pull request for an open-source reviewer queue.

Return strict JSON with these keys:
- section: exactly one of {", ".join(REPORT_SECTIONS)}
- score: an integer from 0 to 1000, where higher means more useful to recommend soon
- summary: concise reviewer-facing summary
- suggested_action: concise next review action

Scoring guidance:
- Prefer actionable, unassigned, well-scoped work with clear user impact.
- Prioritize confirmed bugs and reproducibility blockers over speculative requests.
- Penalize vague, stale, huge, blocked, or poorly specified items.
- Do not invent repository facts beyond the provided item.
""".strip()
