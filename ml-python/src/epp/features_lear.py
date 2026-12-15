"""The inputs of LEAR: one wide row per delivery day, hourly means over the 24 Brussels hours.

For the delivery day D, every input is read through ``read_known_at_issue`` only, so it is what
was known at the issue time of D:

- the price of D-1, D-2, D-3 and D-7,
- the load forecast and the RES forecast of D, D-1 and D-7 (the latest version known at the issue
  time of D, and the ISP copy only for a day that has no forecast file known, the rule of
  ``epp.features.choose_forecast_rows``),
- the weekday of D as 7 dummies.

An input that is not known for every quarter-hour of its day makes its 24 hours NaN, never a
filled value, so the day is incomplete for the model (as for the Ridge features).
"""

from datetime import date, timedelta
from typing import Final

import numpy as np
import numpy.typing as npt
import pandas as pd

from epp.features import (
    FORECAST_PAIRS,
    PRICE,
    PRICE_DAYS_BACK,
    choose_forecast_rows,
    latest_used,
    slots_or_nan,
)
from epp.ingest import admie
from epp.slots import expand_quarter_hours
from epp.store.observations import Snapshot, read_known_at_issue
from epp.timegrid import MARKET_TZ, day_bounds

HOURS: Final = 24
SLOTS_PER_HOUR: Final = 4
PRICE_LAGS: Final = (1, 2, 3, 7)
FORECAST_LAGS: Final = (0, 1, 7)
DOW_COLUMNS: Final = tuple(f"dow_{n}" for n in range(7))


def _hour_columns(name: str, lags: tuple[int, ...]) -> tuple[str, ...]:
    return tuple(f"{name}_d{lag}_h{hour:02d}" for lag in lags for hour in range(HOURS))


# The inputs in the order the model reads them. The dummies come last: they are not scaled.
COLUMNS: Final = (
    *_hour_columns("price", PRICE_LAGS),
    *_hour_columns("load", FORECAST_LAGS),
    *_hour_columns("res", FORECAST_LAGS),
    *DOW_COLUMNS,
)

Floats = npt.NDArray[np.float64]


def _lag_rows(known: pd.DataFrame, lag: int) -> pd.DataFrame:
    """Return the rows of the delivery day ``lag`` days before the day ``day`` that uses them."""
    if known.empty:
        return known
    bounds = {
        day: day_bounds(day - timedelta(days=lag), MARKET_TZ) for day in known["day"].unique()
    }
    starts = known["day"].map({day: start for day, (start, _) in bounds.items()})
    ends = known["day"].map({day: end for day, (_, end) in bounds.items()})
    return known[(known["ts_utc"] >= starts) & (known["ts_utc"] < ends)].reset_index(drop=True)


def _hourly_means(rows: pd.DataFrame, days: list[date], lag: int) -> Floats:
    """Return the 24 hourly means of the day ``lag`` days before each day, NaN if not complete.

    ``rows`` are the rows of one series on those days, as ``_lag_rows`` returns them.
    """
    by_day = dict(iter(expand_quarter_hours(rows).groupby("day")))
    means = np.full((len(days), HOURS), np.nan)
    for i, day in enumerate(days):
        group = by_day.get(day)
        prices = None if group is None else group.set_index("ts_utc")["value"]
        slots = slots_or_nan(prices, day - timedelta(days=lag))
        means[i] = slots.reshape(HOURS, SLOTS_PER_HOUR).mean(axis=1)
    return means


def build_lear_inputs(snapshot: Snapshot, days: list[date]) -> pd.DataFrame:
    """Return the LEAR inputs of ``days``, one row per day, as known at its issue time.

    Columns: ``day``, ``available_at`` (the latest ``available_at`` of the rows the day used, NaT
    if it used none), then ``COLUMNS``. A missing input is NaN.
    """
    blocks: list[Floats] = []
    latest: list[pd.Series] = []
    prices = read_known_at_issue(snapshot, [PRICE], days, days_back=PRICE_DAYS_BACK)
    for lag in PRICE_LAGS:
        rows = _lag_rows(prices, lag)
        blocks.append(_hourly_means(rows, days, lag))
        latest.append(latest_used(rows, before_day=False))
    forecasts = read_known_at_issue(
        snapshot, [*FORECAST_PAIRS, *FORECAST_PAIRS.values()], days, days_back=max(FORECAST_LAGS)
    )
    chosen = {lag: choose_forecast_rows(_lag_rows(forecasts, lag)) for lag in FORECAST_LAGS}
    for series in (admie.LOAD_FORECAST_SERIES, admie.RES_FORECAST_SERIES):
        for lag, rows in chosen.items():
            of_series = rows[rows["series_id"] == series]
            blocks.append(_hourly_means(of_series, days, lag))
            latest.append(latest_used(of_series, before_day=False))
    weekdays = np.eye(len(DOW_COLUMNS))[[day.weekday() for day in days]]
    values = pd.DataFrame(np.hstack([*blocks, weekdays]), columns=list(COLUMNS))
    per_day = pd.concat(latest, axis=1).max(axis=1).reindex(days)
    head = pd.DataFrame({"day": days, "available_at": pd.to_datetime(per_day.to_numpy(), utc=True)})
    return pd.concat([head, values], axis=1)
