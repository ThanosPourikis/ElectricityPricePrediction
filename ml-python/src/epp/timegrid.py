"""The time grid: delivery days, their UTC bounds and the quarter-hour expansion.

Delivery days in this project are SDAC market-time days (``MARKET_TZ``, Europe/Brussels).
Athens and Brussels switch DST at the same UTC instant, so a day is 23, 24 or 25 hours long
in both zones; only the day boundary differs, by one hour. Everything is stored and compared
in UTC. Datetimes must be timezone-aware.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Final
from zoneinfo import ZoneInfo

MARKET_TZ: Final = ZoneInfo("Europe/Brussels")
QUARTER_HOUR_MINUTES: Final = 15


@dataclass(frozen=True)
class Point:
    """One value for the interval starting at ``ts_utc`` and lasting ``resolution_minutes``."""

    ts_utc: datetime
    value: float
    resolution_minutes: int


def _require_aware(value: datetime) -> None:
    if value.tzinfo is None:
        msg = "datetime must be timezone-aware"
        raise ValueError(msg)


def day_bounds(day: date, tz: ZoneInfo) -> tuple[datetime, datetime]:
    """Return the UTC start (inclusive) and end (exclusive) of the local day ``day`` in ``tz``."""
    start = datetime.combine(day, time(), tzinfo=tz)
    end = datetime.combine(day + timedelta(days=1), time(), tzinfo=tz)
    return start.astimezone(UTC), end.astimezone(UTC)


def delivery_day(ts_utc: datetime, tz: ZoneInfo) -> date:
    """Return the local calendar day in ``tz`` that contains the instant ``ts_utc``."""
    _require_aware(ts_utc)
    return ts_utc.astimezone(tz).date()


def expand_to_quarter_hours(points: Iterable[Point]) -> list[Point]:
    """Split 30 and 60 minute points into 15 minute points that repeat the value."""
    expanded: list[Point] = []
    for point in points:
        if point.resolution_minutes % QUARTER_HOUR_MINUTES != 0:
            msg = f"resolution {point.resolution_minutes} is not a multiple of 15 minutes"
            raise ValueError(msg)
        step = timedelta(minutes=QUARTER_HOUR_MINUTES)
        expanded.extend(
            Point(point.ts_utc + i * step, point.value, QUARTER_HOUR_MINUTES)
            for i in range(point.resolution_minutes // QUARTER_HOUR_MINUTES)
        )
    return expanded
