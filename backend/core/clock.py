"""clock.py - "today" in the user's timezone (overridable in tests)."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from config import CFG


def now() -> datetime:
    return datetime.now(ZoneInfo(CFG.timezone))


def today() -> date:
    return CFG.fake_today or now().date()


def week_start(d: date) -> date:
    """Monday of the week containing d."""
    return d - timedelta(days=d.weekday())


def stamp() -> str:
    return now().isoformat(timespec="seconds")
