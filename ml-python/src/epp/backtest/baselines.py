"""The three baseline forecasts of the day-ahead price, read as known at each issue time.

A forecast is the price of a reference day at the same wall-clock quarter-hour (see `epp.slots`).
"""

import logging
from datetime import date, timedelta

import numpy as np
import pandas as pd

from epp.ingest import henex
from epp.slots import (
    SLOTS_PER_DAY,
    MissingPricesError,
    day_slots,
    expand_quarter_hours,
    to_intervals,
)
from epp.store.observations import Snapshot, read_known_at_issue

logger = logging.getLogger(__name__)

MODELS = ("yesterday", "last_week", "epf_naive")
# Monday, Saturday and Sunday: the EPF naive forecast uses the same day of the week before.
LAST_WEEK_WEEKDAYS = (0, 5, 6)


def forecast_baselines(snapshot: Snapshot, days: list[date]) -> pd.DataFrame:
    """Return the three baseline forecasts of every interval of ``days``.

    Columns: ``day``, ``ts_utc`` and one per model. Each day reads only what was known at its own
    issue time. If a reference day was not known then, all three forecasts of the day are NaN.
    """
    known = read_known_at_issue(snapshot, [henex.SERIES_ID], days, days_back=7)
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
