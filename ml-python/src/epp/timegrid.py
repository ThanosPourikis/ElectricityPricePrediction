"""The time grid: delivery days, their UTC bounds and the quarter-hour expansion.

Delivery days in this project are SDAC market-time days (``MARKET_TZ``, Europe/Brussels).
Athens and Brussels switch DST at the same UTC instant, so a day is 23, 24 or 25 hours long
in both zones; only the day boundary differs, by one hour. The HEnEx and ADMIE files label
their intervals with Brussels wall-clock time. Everything is stored and compared in UTC.
Datetimes must be timezone-aware.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Final
from zoneinfo import ZoneInfo

import pandas as pd

MARKET_TZ: Final = ZoneInfo("Europe/Brussels")
QUARTER_HOUR_MINUTES: Final = 15
# The forecast for delivery day D is issued at this Athens time on D-1, before the gate closure
# at 13:00. docs/data-availability.md has the evidence that the inputs are out by then.
ISSUE_TZ: Final = ZoneInfo("Europe/Athens")
ISSUE_TIME: Final = time(10)


@dataclass(frozen=True)
class Point:
    """One value for the interval starting at ``ts_utc`` and lasting ``resolution_minutes``."""

    ts_utc: datetime
    value: float
    resolution_minutes: int


@dataclass(frozen=True)
class Vintage:
    """The points of one published file: delivery day ``day`` (Brussels) and when it came out."""

    day: date
    issued_at: datetime
    points: list[Point]


def require_aware(**moments: datetime) -> None:
    """Raise ``ValueError`` naming the first of the given datetimes that is naive."""
    for name, moment in moments.items():
        if moment.tzinfo is None:
            msg = f"{name} must be timezone-aware"
            raise ValueError(msg)


def days_between(start: date, end: date) -> list[date]:
    """Return the days of ``[start, end)``."""
    return [stamp.date() for stamp in pd.date_range(start, end, inclusive="left")]


def day_bounds(day: date, tz: ZoneInfo) -> tuple[datetime, datetime]:
    """Return the UTC start (inclusive) and end (exclusive) of the local day ``day`` in ``tz``."""
    start = datetime.combine(day, time(), tzinfo=tz)
    end = datetime.combine(day + timedelta(days=1), time(), tzinfo=tz)
    return start.astimezone(UTC), end.astimezone(UTC)


def issue_time(day: date) -> datetime:
    """Return the UTC time at which the forecast for the delivery day ``day`` is issued."""
    return datetime.combine(day - timedelta(days=1), ISSUE_TIME, ISSUE_TZ).astimezone(UTC)


def daily_point(day: date, value: float) -> Point:
    """Return the point of one value for the whole Brussels delivery day ``day``.

    It starts at the start of the day and its resolution is the length of that day in minutes
    (1380, 1440 or 1500), so ``check_coverage`` treats it like any other series.
    """
    start, end = day_bounds(day, MARKET_TZ)
    return Point(start, value, int((end - start) / timedelta(minutes=1)))


def delivery_day(ts_utc: datetime, tz: ZoneInfo) -> date:
    """Return the local calendar day in ``tz`` that contains the instant ``ts_utc``."""
    require_aware(ts_utc=ts_utc)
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
