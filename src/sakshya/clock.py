"""Injectable clock: the run date comes from here, never from a literal in the pipeline."""
from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Protocol


class Clock(Protocol):
    def today(self) -> str: ...


class SystemClock:
    """Today's date in UTC, ISO format."""

    def today(self) -> str:
        return datetime.now(timezone.utc).date().isoformat()


class FixedClock:
    def __init__(self, day: str | date):
        self._day = day.isoformat() if isinstance(day, date) else date.fromisoformat(day).isoformat()

    def today(self) -> str:
        return self._day


def resolve_today(today: str | None = None, clock: Clock | None = None) -> str:
    """An explicit date wins (validated as ISO), otherwise the clock (system clock by default)."""
    if today:
        return date.fromisoformat(today).isoformat()
    return (clock or SystemClock()).today()
