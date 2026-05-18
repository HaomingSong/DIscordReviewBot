from __future__ import annotations

from pathlib import Path

from sqlalchemy import inspect, text

from reviewer_bot.ask.index import search_messages
from reviewer_bot.db import create_db_engine, init_db
from reviewer_bot.db.cleanup import (
    available_cache_tables,
    clear_all_cache_tables,
    clear_cache_table,
    rebuild_discord_messages_fts,
)
from reviewer_bot.db.models import Assignment, DiscordMessage, User, utcnow


def test_init_db_drops_legacy_repos_table(tmp_path: Path) -> None:
    engine = create_db_engine(f"sqlite:///{tmp_path / 'legacy.sqlite3'}")
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE repos (id INTEGER PRIMARY KEY, full_name TEXT)"))

    init_db(engine)

    assert "repos" not in inspect(engine).get_table_names()


def test_cache_table_list_excludes_removed_repo_registry() -> None:
    tables = available_cache_tables()

    assert "repos" not in tables
    assert {"users", "assignments", "github_items", "discord_messages"} <= set(tables)


def test_clear_cache_table_is_independent(session) -> None:
    session.add(User(discord_user_id="1", discord_display_name="Alice", github_login="alice"))
    session.add(
        Assignment(
            repo_full_name="owner/repo",
            item_number=123,
            item_type="issue",
            discord_user_id="1",
            discord_display_name="Alice",
            github_login="alice",
            source="discord_manual",
        )
    )
    session.commit()

    result = clear_cache_table(session, "users")

    assert result.table_name == "users"
    assert result.deleted_rows == 1
    assert session.query(User).count() == 0
    assert session.query(Assignment).count() == 1


def test_clear_discord_messages_updates_fts(session) -> None:
    session.add(
        DiscordMessage(
            message_id="m1",
            guild_id="g1",
            channel_id="c1",
            author_id="u1",
            author_display_name="Alice",
            content="unique cleanup token",
            created_at_discord=utcnow(),
        )
    )
    session.commit()
    assert search_messages(session, "unique", limit=5)

    result = clear_cache_table(session, "discord_messages")

    assert result.deleted_rows == 1
    assert session.query(DiscordMessage).count() == 0
    assert search_messages(session, "unique", limit=5) == []


def test_rebuild_discord_messages_fts_keeps_index_usable(session) -> None:
    session.add(
        DiscordMessage(
            message_id="m1",
            guild_id="g1",
            channel_id="c1",
            author_id="u1",
            author_display_name="Alice",
            content="rebuildable cleanup token",
            created_at_discord=utcnow(),
        )
    )
    session.commit()

    rebuild_discord_messages_fts(session)

    assert search_messages(session, "rebuildable", limit=5)


def test_clear_all_cache_tables(session) -> None:
    session.add(User(discord_user_id="1", discord_display_name="Alice", github_login="alice"))
    session.add(
        DiscordMessage(
            message_id="m1",
            guild_id="g1",
            channel_id="c1",
            author_id="u1",
            author_display_name="Alice",
            content="clear all token",
            created_at_discord=utcnow(),
        )
    )
    session.commit()

    results = clear_all_cache_tables(session)

    assert {result.table_name for result in results} == set(available_cache_tables())
    assert session.query(User).count() == 0
    assert session.query(DiscordMessage).count() == 0
