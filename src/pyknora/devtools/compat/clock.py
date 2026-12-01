"""Deterministic UTC clock for fakes, seeds, and tests."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

DEFAULT_START_TIME = datetime(2026, 12, 1, 0, 0, 0, tzinfo=UTC)


class FakeClock:
    """Controllable UTC clock with explicit advancement."""

    def __init__(self, initial: datetime | None = None) -> None:
        dt = DEFAULT_START_TIME if initial is None else initial
        if dt.tzinfo is None:
            raise ValueError("FakeClock requires timezone-aware UTC datetime.")
        self._current = dt.astimezone(UTC)

    def now(self) -> datetime:
        """Return current deterministic UTC timestamp."""
        return self._current

    def advance(self, delta: timedelta) -> datetime:
        """Advance the clock by delta and return the updated UTC timestamp."""
        self._current = self._current + delta
        return self._current

    def set_time(self, dt: datetime) -> datetime:
        """Set clock to an explicit timezone-aware UTC timestamp."""
        if dt.tzinfo is None:
            raise ValueError("FakeClock requires timezone-aware UTC datetime.")
        self._current = dt.astimezone(UTC)
        return self._current
