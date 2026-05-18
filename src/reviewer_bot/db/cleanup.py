from __future__ import annotations

import argparse
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import Engine, Table, inspect, text
from sqlalchemy.orm import Session

from reviewer_bot.config import apply_proxy_environment, get_settings
from reviewer_bot.db.migrations import init_db
from reviewer_bot.db.models import (
    Assignment,
    DiscordMessage,
    GitHubItem,
    ItemEvaluation,
    OAuthState,
    ReportItem,
    ReportRun,
    SchedulerLock,
    SyncCursor,
    User,
)
from reviewer_bot.db.session import create_db_engine, create_session_factory


@dataclass(frozen=True)
class ClearResult:
    table_name: str
    deleted_rows: int


CACHE_TABLE_ORDER: tuple[str, ...] = (
    "oauth_states",
    "users",
    "github_items",
    "item_evaluations",
    "assignments",
    "discord_messages",
    "report_runs",
    "report_items",
    "sync_cursors",
    "scheduler_locks",
)

CACHE_TABLES: dict[str, Table] = {
    "oauth_states": OAuthState.__table__,
    "users": User.__table__,
    "github_items": GitHubItem.__table__,
    "item_evaluations": ItemEvaluation.__table__,
    "assignments": Assignment.__table__,
    "discord_messages": DiscordMessage.__table__,
    "report_runs": ReportRun.__table__,
    "report_items": ReportItem.__table__,
    "sync_cursors": SyncCursor.__table__,
    "scheduler_locks": SchedulerLock.__table__,
}


def available_cache_tables() -> tuple[str, ...]:
    return CACHE_TABLE_ORDER


def clear_cache_table(session: Session, table_name: str) -> ClearResult:
    table = CACHE_TABLES.get(table_name)
    if table is None:
        raise ValueError(f"Unknown cache table: {table_name}")
    result = session.execute(table.delete())
    session.commit()
    if table_name == "discord_messages":
        rebuild_discord_messages_fts(session)
    return ClearResult(table_name=table_name, deleted_rows=result.rowcount or 0)


def clear_all_cache_tables(session: Session) -> list[ClearResult]:
    return [clear_cache_table(session, table_name) for table_name in CACHE_TABLE_ORDER]


def rebuild_discord_messages_fts(session: Session) -> None:
    bind = session.get_bind()
    if bind.dialect.name != "sqlite":
        return
    existing_tables = inspect(bind).get_table_names()
    if "discord_messages_fts" not in existing_tables:
        return
    session.execute(
        text("INSERT INTO discord_messages_fts(discord_messages_fts) VALUES('rebuild')")
    )
    session.commit()


def vacuum_database(engine: Engine) -> None:
    if engine.dialect.name != "sqlite":
        return
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
        connection.execute(text("VACUUM"))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="reviewer-bot-db",
        description="Local database maintenance commands for reviewer_bot.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("list", help="List independently clearable database tables.")

    clear_parser = subparsers.add_parser("clear", help="Clear one table, or all clearable tables.")
    clear_parser.add_argument(
        "target",
        choices=(*CACHE_TABLE_ORDER, "all"),
        help="Table name to clear, or 'all'.",
    )
    clear_parser.add_argument(
        "--yes",
        action="store_true",
        help="Required confirmation flag for destructive cleanup.",
    )
    clear_parser.add_argument(
        "--vacuum",
        action="store_true",
        help="Run SQLite VACUUM after clearing data.",
    )

    subparsers.add_parser(
        "rebuild-fts",
        help="Rebuild the derived Discord message FTS index from discord_messages.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    settings = get_settings()
    apply_proxy_environment(settings)
    engine = create_db_engine(settings.database_url)
    init_db(engine)
    session_factory = create_session_factory(engine)

    if args.command == "list":
        for table_name in CACHE_TABLE_ORDER:
            print(table_name)
        print("discord_messages_fts: derived SQLite FTS index; use rebuild-fts")
        return

    if args.command == "rebuild-fts":
        with session_factory() as session:
            rebuild_discord_messages_fts(session)
        print("Rebuilt discord_messages_fts.")
        return

    if args.command == "clear":
        if not args.yes:
            raise SystemExit("Refusing to clear database data without --yes.")
        with session_factory() as session:
            results = (
                clear_all_cache_tables(session)
                if args.target == "all"
                else [clear_cache_table(session, args.target)]
            )
        if args.vacuum:
            vacuum_database(engine)
        for result in results:
            print(f"{result.table_name}: deleted {result.deleted_rows} row(s)")


if __name__ == "__main__":
    main()
