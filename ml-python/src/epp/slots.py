"""The wall-clock slots of a delivery day, shared by the baselines and the features.

A delivery day is laid out as 96 wall-clock slots (Brussels), so a 92 or 100 quarter-hour day
lines up with a normal one. Prices before 2025-10-01 are hourly and are expanded to 15 minutes
first.
"""

from datetime import date

import numpy as np
import numpy.typing as npt
import pandas as pd

from epp.errors import EppError
from epp.timegrid import MARKET_TZ, QUARTER_HOUR_MINUTES, day_bounds

SLOTS_PER_DAY = 24 * 60 // QUARTER_HOUR_MINUTES
_STEP = pd.Timedelta(minutes=QUARTER_HOUR_MINUTES)


class MissingPricesError(EppError):
    """A reference day has no value, or not for every quarter-hour."""


def expand_quarter_hours(frame: pd.DataFrame) -> pd.DataFrame:
    """Repeat each 30 or 60 minute row (``ts_utc``, ``resolution_minutes``) as 15 minute rows."""
    repeats = frame["resolution_minutes"] // QUARTER_HOUR_MINUTES
    expanded = frame.loc[frame.index.repeat(repeats)].copy()
    expanded["ts_utc"] += expanded.groupby(level=0).cumcount() * _STEP
    expanded["resolution_minutes"] = QUARTER_HOUR_MINUTES
    return expanded.reset_index(drop=True)


def intervals(day: date) -> pd.DatetimeIndex:
    """Return the UTC start of every real quarter-hour of the delivery day (92, 96 or 100)."""
    start, end = day_bounds(day, MARKET_TZ)
    return pd.date_range(start, end, freq=_STEP, inclusive="left")


def slot_numbers(stamps: pd.DatetimeIndex) -> npt.NDArray[np.int_]:
    """Return the wall-clock quarter-hour of the day (0 to 95) of each timestamp."""
    local = stamps.tz_convert(MARKET_TZ)
    return np.asarray(local.hour * 4 + local.minute // QUARTER_HOUR_MINUTES)


def day_slots(prices: pd.Series, day: date) -> npt.NDArray[np.float64]:
    """Return the 96 wall-clock quarter-hour prices of ``day`` from prices indexed by UTC time.

    The spring hour that does not exist is interpolated linearly between its neighbours, and the
    autumn hour that occurs twice is the mean of its two occurrences.
    """
    stamps = intervals(day)
    values = prices.reindex(stamps)
    if values.isna().any():
        msg = f"{day}: {int(values.isna().sum())} of {len(stamps)} quarter-hours have no price"
        raise MissingPricesError(msg)
    slots = (
        pd.Series(values.to_numpy())
        .groupby(slot_numbers(stamps))
        .mean()
        .reindex(range(SLOTS_PER_DAY))
        .interpolate()
    )
    return np.asarray(slots, dtype=np.float64)


def to_intervals(slots: npt.NDArray[np.float64], day: date) -> pd.Series:
    """Return the real intervals of ``day`` (UTC) with the value of their wall-clock slot."""
    stamps = intervals(day)
    return pd.Series(slots[slot_numbers(stamps)], index=stamps)
