"""Checks on parsed points. They run before anything is written."""

import logging
from collections import Counter
from collections.abc import Sequence
from datetime import date, timedelta
from typing import Final

from epp.errors import EppError
from epp.ingest.availability import WEATHER_SERIES_PREFIX
from epp.ingest.henex import SERIES_ID as PRICE_SERIES
from epp.timegrid import MARKET_TZ, Point, day_bounds

logger = logging.getLogger(__name__)

# SDAC harmonised min and max clearing prices in EUR/MWh (NEMO Committee notes). The max is
# 4000 from 2022-05-10 and the min is -600 from trading day 2026-05-28 (-500 before). The
# wider bound is applied to all history, so the check never rejects a valid older price.
PRICE_MIN: Final = -600.0
PRICE_MAX: Final = 4000.0


class DataCheckError(EppError):
    """A data check failed. Nothing from the request is written."""

    def __init__(self, series_id: str, reason: str, day: date | None = None) -> None:
        where = f" on {day.isoformat()}" if day is not None else ""
        super().__init__(f"data check failed for {series_id}{where}: {reason}")
        self.series_id = series_id
        self.day = day
        self.reason = reason


def check_no_duplicates(series_id: str, points: Sequence[Point]) -> None:
    """Fail if two points share a ``ts_utc``."""
    counts = Counter(p.ts_utc for p in points)
    duplicates = sorted(ts for ts, n in counts.items() if n > 1)
    if duplicates:
        first = duplicates[0]
        reason = f"{len(duplicates)} duplicate timestamps, first {first.isoformat()}"
        raise DataCheckError(series_id, reason, first.astimezone(MARKET_TZ).date())


def check_coverage(series_id: str, points: Sequence[Point], start: date, end: date) -> None:
    """Fail unless every Brussels delivery day in ``[start, end)`` is covered exactly once.

    The sum of the point durations must equal the day length (23, 24 or 25 hours), with no
    overlap and no gap, whatever the resolution: 92, 96 or 100 quarter-hours, 46, 48 or 50
    half-hours, or 23, 24 or 25 hourly values. It also holds for days that mix resolutions.
    """
    ordered = sorted(points, key=lambda p: p.ts_utc)
    day = start
    while day < end:
        day_start, day_end = day_bounds(day, MARKET_TZ)
        expected = day_start
        for point in (p for p in ordered if day_start <= p.ts_utc < day_end):
            if point.ts_utc < expected:
                raise DataCheckError(series_id, f"overlap at {point.ts_utc.isoformat()}", day)
            if point.ts_utc > expected:
                raise DataCheckError(series_id, f"gap starting at {expected.isoformat()}", day)
            expected = point.ts_utc + timedelta(minutes=point.resolution_minutes)
        if expected < day_end:
            raise DataCheckError(series_id, f"gap starting at {expected.isoformat()}", day)
        if expected > day_end:
            raise DataCheckError(series_id, f"data runs past the end of the day {day_end}", day)
        day += timedelta(days=1)


def check_price_limits(series_id: str, points: Sequence[Point]) -> None:
    """Fail if a price lies outside the SDAC clearing limits."""
    for point in points:
        if not PRICE_MIN <= point.value <= PRICE_MAX:
            reason = f"price {point.value} at {point.ts_utc.isoformat()} is outside the limits"
            raise DataCheckError(series_id, reason, point.ts_utc.astimezone(MARKET_TZ).date())


def run_checks(series_id: str, points: Sequence[Point], start: date, end: date) -> None:
    """Run the checks for a series over the delivery days ``[start, end)``.

    Weather series are checked for duplicates only. Logs and re-raises any failure.
    """
    try:
        check_no_duplicates(series_id, points)
        if not series_id.startswith(WEATHER_SERIES_PREFIX):
            check_coverage(series_id, points, start, end)
        if series_id == PRICE_SERIES:
            check_price_limits(series_id, points)
    except DataCheckError:
        logger.exception("data check failed", extra={"series": series_id})
        raise
