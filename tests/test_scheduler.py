from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy.orm import Session

from reviewer_bot.scheduler import acquire_lock, build_weekly_report_trigger


def test_scheduler_uses_paris_monday_10() -> None:
    trigger = build_weekly_report_trigger()
    assert str(trigger.timezone) == "Europe/Paris"
    next_fire = trigger.get_next_fire_time(None, datetime(2026, 5, 17, tzinfo=UTC))
    assert next_fire is not None
    assert next_fire.weekday() == 0
    assert next_fire.hour == 10
    assert str(next_fire.tzinfo) == "Europe/Paris"


def test_scheduler_lock_prevents_duplicate(session: Session) -> None:
    assert acquire_lock(session, lock_name="weekly", ttl_seconds=60, owner="a") is True
    assert acquire_lock(session, lock_name="weekly", ttl_seconds=60, owner="b") is False
