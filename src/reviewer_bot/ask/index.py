from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.orm import Session


def search_messages(session: Session, query: str, *, limit: int = 10) -> list[dict[str, str]]:
    rows = session.execute(
        text(
            """
            SELECT dm.message_id, dm.author_display_name, dm.content, dm.created_at_discord
            FROM discord_messages_fts fts
            JOIN discord_messages dm ON dm.id = fts.rowid
            WHERE discord_messages_fts MATCH :query
            ORDER BY rank
            LIMIT :limit
            """
        ),
        {"query": _sanitize_fts_query(query), "limit": limit},
    )
    return [
        {
            "message_id": str(row.message_id),
            "author_display_name": row.author_display_name,
            "content": row.content,
            "created_at_discord": str(row.created_at_discord),
        }
        for row in rows
    ]


def _sanitize_fts_query(query: str) -> str:
    terms = [term.strip().replace('"', "") for term in query.split() if term.strip()]
    return " OR ".join(f'"{term}"' for term in terms) or '""'
