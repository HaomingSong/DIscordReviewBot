from __future__ import annotations

from typing import Protocol

from sqlalchemy.orm import Session

from reviewer_bot.ask.index import search_messages


class AskLLMProtocol(Protocol):
    async def answer(self, *, question: str, context: list[dict[str, str]]) -> str: ...


class AskService:
    def __init__(self, llm: AskLLMProtocol | None = None) -> None:
        self.llm = llm

    async def answer(self, session: Session, *, question: str, limit: int = 10) -> str:
        context = search_messages(session, question, limit=limit)
        if not context:
            return "I do not have relevant indexed Discord history for that question."
        if self.llm is not None:
            return await self.llm.answer(question=question, context=context)
        snippets = "\n".join(
            f"- {row['created_at_discord']} {row['author_display_name']}: {row['content']}"
            for row in context[:5]
        )
        return f"Relevant indexed messages:\n{snippets}"
