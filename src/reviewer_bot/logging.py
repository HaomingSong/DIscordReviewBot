from __future__ import annotations

import asyncio
import logging
from logging import Handler, LogRecord
from logging.handlers import RotatingFileHandler
from pathlib import Path
from sys import stderr


class _TaskNameFilter(logging.Filter):
    def filter(self, record: LogRecord) -> bool:
        try:
            task = asyncio.current_task()
        except RuntimeError:
            task = None
        record.task_name = task.get_name() if task else "-"
        return True


class _NameOrMessageFilter(logging.Filter):
    def __init__(
        self,
        *,
        name_prefixes: tuple[str, ...] = (),
        message_fragments: tuple[str, ...] = (),
    ) -> None:
        super().__init__()
        self.name_prefixes = name_prefixes
        self.message_fragments = message_fragments

    def filter(self, record: LogRecord) -> bool:
        if record.name.startswith(self.name_prefixes):
            return True
        message = record.getMessage()
        return any(fragment in message for fragment in self.message_fragments)


def configure_logging(
    level: str = "INFO",
    *,
    log_dir: Path | str = Path("logs"),
    max_bytes: int = 10 * 1024 * 1024,
    backup_count: int = 10,
) -> None:
    log_path = Path(log_dir)
    log_path.mkdir(parents=True, exist_ok=True)

    root = logging.getLogger()
    for handler in list(root.handlers):
        root.removeHandler(handler)
        handler.close()
    root.setLevel(getattr(logging, level.upper(), logging.INFO))

    formatter = logging.Formatter(
        "%(asctime)s %(levelname)s [%(process)d:%(threadName)s:%(task_name)s] %(name)s %(message)s"
    )

    handlers: list[Handler] = [
        _stream_handler(formatter),
        _rotating_handler(log_path / "app.log", formatter, max_bytes, backup_count),
        _rotating_handler(
            log_path / "github.log",
            formatter,
            max_bytes,
            backup_count,
            _NameOrMessageFilter(
                name_prefixes=("reviewer_bot.github",),
                message_fragments=("api.github.com", "github.com/login"),
            ),
        ),
        _rotating_handler(
            log_path / "llm.log",
            formatter,
            max_bytes,
            backup_count,
            _NameOrMessageFilter(name_prefixes=("reviewer_bot.llm",)),
        ),
        _rotating_handler(
            log_path / "discord.log",
            formatter,
            max_bytes,
            backup_count,
            _NameOrMessageFilter(
                name_prefixes=("discord", "reviewer_bot.discord", "reviewer_bot.safe_discord")
            ),
        ),
        _rotating_handler(
            log_path / "scheduler.log",
            formatter,
            max_bytes,
            backup_count,
            _NameOrMessageFilter(name_prefixes=("apscheduler", "reviewer_bot.scheduler")),
        ),
    ]

    task_filter = _TaskNameFilter()
    for handler in handlers:
        handler.addFilter(task_filter)
        root.addHandler(handler)

    logging.getLogger("httpx").setLevel(logging.INFO)


def _stream_handler(formatter: logging.Formatter) -> Handler:
    handler = logging.StreamHandler(stderr)
    handler.setFormatter(formatter)
    return handler


def _rotating_handler(
    path: Path,
    formatter: logging.Formatter,
    max_bytes: int,
    backup_count: int,
    record_filter: logging.Filter | None = None,
) -> Handler:
    handler = RotatingFileHandler(
        path,
        maxBytes=max_bytes,
        backupCount=backup_count,
        encoding="utf-8",
    )
    handler.setFormatter(formatter)
    if record_filter is not None:
        handler.addFilter(record_filter)
    return handler
