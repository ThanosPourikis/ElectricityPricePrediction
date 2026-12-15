"""The three baseline forecasts of the day-ahead price, read as known at each issue time.

A forecast is the price of a reference day at the same wall-clock quarter-hour. A delivery day is
laid out as 96 wall-clock slots (Brussels), so a 92 or 100 quarter-hour day lines up with a
normal one. Prices before 2025-10-01 are hourly and are expanded to 15 minutes first.
"""

import logging
from datetime import date, timedelta

import numpy as np
import numpy.typing as npt
import pandas as pd

from epp.errors import EppError
from epp.ingest import henex
from epp.store.observations import Connection, read_known_at_issue
from epp.timegrid import MARKET_TZ, QUARTER_HOUR_MINUTES, day_bounds

logger = logging.getLogger(__name__)

MODELS = ("yesterday", "last_week", "epf_naive")
SLOTS_PER_DAY = 24 * 60 // QUARTER_HOUR_MINUTES
# Monday, Saturday and Sunday: the EPF naive forecast uses the same day of the week before.
LAST_WEEK_WEEKDAYS = (0, 5, 6)
_STEP = pd.Timedelta(minutes=QUARTER_HOUR_MINUTES)


class MissingPricesError(EppError):
    """A reference day has no price, or not for every quarter-hour."""


def expand_quarter_hours(frame: pd.DataFrame) -> pd.DataFrame:
    """Repeat each 30 or 60 minute row (``ts_utc``, ``resolution_minutes``) as 15 minute rows."""
    repeats = frame["resolution_minutes"] // QUARTER_HOUR_MINUTES
    expanded = frame.loc[frame.index.repeat(repeats)].copy()
    expanded["ts_utc"] += expanded.groupby(level=0).cumcount() * _STEP
    expanded["resolution_minutes"] = QUARTER_HOUR_MINUTES
    return expanded.reset_index(drop=True)


def _intervals(day: date) -> pd.DatetimeIndex:
    """Return the UTC start of every real quarter-hour of the delivery day (92, 96 or 100)."""
    start, end = day_bounds(day, MARKET_TZ)
    return pd.date_range(start, end, freq=_STEP, inclusive="left")


def _slot_numbers(intervals: pd.DatetimeIndex) -> npt.NDArray[np.int_]:
    """Return the wall-clock quarter-hour of the day (0 to 95) of each interval."""
    local = intervals.tz_convert(MARKET_TZ)
    return np.asarray(local.hour * 4 + local.minute // QUARTER_HOUR_MINUTES)


def day_slots(prices: pd.Series, day: date) -> npt.NDArray[np.float64]:
    """Return the 96 wall-clock quarter-hour prices of ``day`` from prices indexed by UTC time.

    The spring hour that does not exist is interpolated linearly between its neighbours, and the
    autumn hour that occurs twice is the mean of its two occurrences.
    """
    intervals = _intervals(day)
    values = prices.reindex(intervals)
    if values.isna().any():
        msg = f"{day}: {int(values.isna().sum())} of {len(intervals)} quarter-hours have no price"
        raise MissingPricesError(msg)
    slots = (
        pd.Series(values.to_numpy())
        .groupby(_slot_numbers(intervals))
        .mean()
        .reindex(range(SLOTS_PER_DAY))
        .interpolate()
    )
    return slots.to_numpy(dtype=np.float64)


def to_intervals(slots: npt.NDArray[np.float64], day: date) -> pd.Series:
    """Return the real intervals of ``day`` (UTC) with the value of their wall-clock slot."""
    intervals = _intervals(day)
    return pd.Series(slots[_slot_numbers(intervals)], index=intervals)


def forecast_baselines(conn: Connection, days: list[date]) -> pd.DataFrame:
    """Return the three baseline forecasts of every interval of ``days``.

    Columns: ``day``, ``ts_utc`` and one per model. Each day reads only what was known at its own
    issue time. If a reference day was not known then, all three forecasts of the day are NaN.
    """
    known = read_known_at_issue(conn, [henex.SERIES_ID], days, days_back=7)
    by_day = dict(iter(expand_quarter_hours(known).groupby("day")))
    unknown: list[date] = []
    frames: list[pd.DataFrame] = []
    for day in days:
        rows = by_day.get(day)
        prices = pd.Series(dtype=float) if rows is None else rows.set_index("ts_utc")["value"]
        try:
            yesterday = day_slots(prices, day - timedelta(days=1))
            last_week = day_slots(prices, day - timedelta(days=7))
        except MissingPricesError:
            unknown.append(day)
            yesterday = last_week = np.full(SLOTS_PER_DAY, np.nan)
        epf_naive = last_week if day.weekday() in LAST_WEEK_WEEKDAYS else yesterday
        frame = pd.DataFrame(
            {
                "day": day,
                "yesterday": to_intervals(yesterday, day),
                "last_week": to_intervals(last_week, day),
                "epf_naive": to_intervals(epf_naive, day),
            }
        )
        frames.append(frame.rename_axis("ts_utc").reset_index())
    if unknown:
        logger.warning(
            "%d days have no baseline forecast because a reference day was not known at issue "
            "time, the first is %s",
            len(unknown),
            unknown[0],
            extra={"days": len(unknown), "first": str(unknown[0])},
        )
    return pd.concat(frames, ignore_index=True)
