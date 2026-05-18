from __future__ import annotations

from sqlalchemy import Engine, text

from reviewer_bot.db.models import Base
from reviewer_bot.db.session import enable_sqlite_wal


def init_db(engine: Engine) -> None:
    enable_sqlite_wal(engine)
    _drop_unused_repo_registry(engine)
    Base.metadata.create_all(engine)
    if engine.dialect.name == "sqlite":
        _create_fts(engine)


def _drop_unused_repo_registry(engine: Engine) -> None:
    with engine.begin() as connection:
        connection.execute(text("DROP TABLE IF EXISTS repos"))


def _create_fts(engine: Engine) -> None:
    with engine.begin() as connection:
        connection.execute(
            text(
                """
                CREATE VIRTUAL TABLE IF NOT EXISTS discord_messages_fts
                USING fts5(content, content='discord_messages', content_rowid='id')
                """
            )
        )
        connection.execute(
            text(
                """
                CREATE TRIGGER IF NOT EXISTS discord_messages_ai
                AFTER INSERT ON discord_messages BEGIN
                    INSERT INTO discord_messages_fts(rowid, content)
                    VALUES (new.id, new.content);
                END
                """
            )
        )
        connection.execute(
            text(
                """
                CREATE TRIGGER IF NOT EXISTS discord_messages_ad
                AFTER DELETE ON discord_messages BEGIN
                    INSERT INTO discord_messages_fts(discord_messages_fts, rowid, content)
                    VALUES('delete', old.id, old.content);
                END
                """
            )
        )
        connection.execute(
            text(
                """
                CREATE TRIGGER IF NOT EXISTS discord_messages_au
                AFTER UPDATE ON discord_messages BEGIN
                    INSERT INTO discord_messages_fts(discord_messages_fts, rowid, content)
                    VALUES('delete', old.id, old.content);
                    INSERT INTO discord_messages_fts(rowid, content)
                    VALUES (new.id, new.content);
                END
                """
            )
        )
