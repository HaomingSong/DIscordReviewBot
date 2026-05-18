from __future__ import annotations

import socket
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger
from sqlalchemy.orm import Session, sessionmaker

from reviewer_bot.db.models import SchedulerLock, utcnow

WEEKLY_REPORT_TIMEZONE = "Europe/Paris"


def build_weekly_report_trigger() -> CronTrigger:
    return CronTrigger(day_of_week="mon", hour=10, minute=0, timezone=WEEKLY_REPORT_TIMEZONE)


def acquire_lock(
    session: Session,
    *,
    lock_name: str,
    ttl_seconds: int,
    owner: str | None = None,
) -> bool:
    owner = owner or socket.gethostname()
    now = utcnow()
    lock = session.get(SchedulerLock, lock_name)
    if lock is not None and _as_aware(lock.locked_until) > now:
        return False
    if lock is None:
        lock = SchedulerLock(lock_name=lock_name, locked_until=now)
    lock.locked_until = now + timedelta(seconds=ttl_seconds)
    lock.owner = owner
    lock.updated_at = now
    session.add(lock)
    session.commit()
    return True


def _as_aware(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


def release_lock(session: Session, *, lock_name: str) -> None:
    lock = session.get(SchedulerLock, lock_name)
    if lock is None:
        return
    lock.locked_until = utcnow()
    lock.updated_at = utcnow()
    session.add(lock)
    session.commit()


def create_scheduler(
    *,
    session_factory: sessionmaker[Session],
    weekly_job: Callable[[], Awaitable[None]],
    test_interval_seconds: int | None = None,
) -> AsyncIOScheduler:
    scheduler = AsyncIOScheduler(timezone=WEEKLY_REPORT_TIMEZONE)
    if test_interval_seconds:
        scheduler.add_job(
            weekly_job,
            IntervalTrigger(seconds=test_interval_seconds),
            id="weekly-report",
        )
    else:
        scheduler.add_job(weekly_job, build_weekly_report_trigger(), id="weekly-report")
    return scheduler
