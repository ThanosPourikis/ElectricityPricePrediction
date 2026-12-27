"""The features of the day-ahead forecast and its training targets, as known at each issue time.

One row per real quarter-hour of each delivery day (92, 96 or 100). Every stored input is read
through ``read_known_at_issue`` only, so nothing published after the issue time of a day can reach
its row. An input that is not known (or not for every quarter-hour of a reference day) gives NaN,
never a filled value: a model decides what to do with a day that has a NaN.

Lags go through the 96 wall-clock slots of ``epp.slots`` (the spring hour interpolated, the
autumn hour averaged). Inputs of the delivery day itself are joined on ``ts_utc``.
To add a feature or a group, change ``GROUPS`` and the builder of its group.
"""

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Final

import holidays
import numpy as np
import numpy.typing as npt
import pandas as pd

from epp.ingest import admie, henex, openmeteo
from epp.slots import (
    SLOTS_PER_DAY,
    MissingPricesError,
    day_slots,
    expand_quarter_hours,
    intervals,
    slot_numbers,
)
from epp.store.observations import Snapshot, read_known_at_issue
from epp.timegrid import MARKET_TZ, day_bounds

logger = logging.getLogger(__name__)

PRICE: Final = henex.SERIES_ID
# The price lags are 1, 2 and 7 days, and the 7 day mean needs the days in between.
PRICE_DAYS_BACK: Final = 7
YEAR_DAYS: Final = 365.25
WEEKDAY_COLUMNS: Final = tuple(f"weekday_{n}" for n in range(7))
PRICE_COLUMNS: Final = (
    "price_d1",
    "price_d2",
    "price_d7",
    "price_mean_d1",
    "price_min_d1",
    "price_max_d1",
    "price_mean_7d",
)
# Ingested but not features: ``other`` collects the rows that fit no series, and storage is 0 for
# every day until 2026-04-01, so its scale is meaningless when it starts.
_HENEX_SERIES: Final = tuple(
    s for s in henex.VOLUME_SERIES_IDS if s not in (henex.OTHER_SERIES, henex.STORAGE_SERIES)
)
_REQUIREMENTS: Final = (
    admie.MANDATORY_HYDRO_SERIES,
    admie.COMMISSIONING_SERIES,
    admie.RESERVE_UP_SERIES,
    admie.RESERVE_DOWN_SERIES,
)
_AVAILABILITY: Final = (admie.LIGNITE_SERIES, admie.GAS_SERIES, admie.HYDRO_SERIES)


@dataclass(frozen=True)
class Group:
    """A set of features: the stored series it reads and the columns it adds."""

    series: tuple[str, ...]
    columns: tuple[str, ...]


# The one place that names the groups, their series and their columns.
GROUPS: Final = {
    "base": Group(
        (
            PRICE,
            admie.LOAD_FORECAST_SERIES,
            admie.RES_FORECAST_SERIES,
            admie.LOAD_ISP_SERIES,
            admie.RES_ISP_SERIES,
        ),
        (
            *PRICE_COLUMNS,
            "load_forecast",
            "res_forecast",
            "net_load",
            *WEEKDAY_COLUMNS,
            "holiday",
            "doy_sin",
            "doy_cos",
        ),
    ),
    "weather": Group(openmeteo.SERIES_IDS, tuple(openmeteo.VARIABLES)),
    "henex": Group(_HENEX_SERIES, _HENEX_SERIES),
    "requirements": Group(_REQUIREMENTS, _REQUIREMENTS),
    "availability": Group(_AVAILABILITY, _AVAILABILITY),
}

# What a builder returns: its columns, aligned to the grid, and the latest ``available_at`` of
# the inputs it used for each day.
_Built = tuple[pd.DataFrame, pd.Series]
_Builder = Callable[[Snapshot, list[date], pd.DataFrame], _Built]


def feature_columns(groups: Sequence[str]) -> list[str]:
    """Return the feature columns of ``groups``, in the order of ``GROUPS``."""
    return [column for name, group in GROUPS.items() if name in groups for column in group.columns]


def _grid(days: list[date]) -> pd.DataFrame:
    """Return ``day``, ``ts_utc`` and the wall-clock ``slot`` of every real quarter-hour."""
    frames = []
    for day in days:
        stamps = intervals(day)
        frames.append(pd.DataFrame({"day": day, "ts_utc": stamps, "slot": slot_numbers(stamps)}))
    return pd.concat(frames, ignore_index=True)


def _positions(grid: pd.DataFrame, days: list[date]) -> npt.NDArray[np.intp]:
    """Return the index in ``days`` of the delivery day of each grid row."""
    return np.asarray(grid["day"].map({day: i for i, day in enumerate(days)}), dtype=np.intp)


def slots_or_nan(prices: pd.Series | None, day: date) -> npt.NDArray[np.float64]:
    """Return the 96 slots of ``day``, or all NaN if the day is not known for every quarter-hour."""
    if prices is not None:
        try:
            return day_slots(prices, day)
        except MissingPricesError:
            pass
    return np.full(SLOTS_PER_DAY, np.nan)


def latest_used(known: pd.DataFrame, *, before_day: bool) -> pd.Series:
    """Return the latest ``available_at`` per day of the rows a day uses.

    With ``before_day`` only the rows before the start of the day are used (the lags), otherwise
    all rows read for the day are.
    """
    if before_day and not known.empty:
        starts = {day: day_bounds(day, MARKET_TZ)[0] for day in known["day"].unique()}
        known = known[known["ts_utc"] < known["day"].map(starts)]
    return known.groupby("day")["available_at"].max()


def _by_slot(
    values: npt.NDArray[np.float64], grid: pd.DataFrame, days: list[date], columns: Sequence[str]
) -> pd.DataFrame:
    """Spread ``values`` (day, slot, column) over the grid rows by their day and slot."""
    flat = values[_positions(grid, days), grid["slot"].to_numpy()]
    return pd.DataFrame(flat, columns=list(columns), index=grid.index)


def _spread(known: pd.DataFrame, series: Sequence[str], grid: pd.DataFrame) -> _Built:
    """Return the values of the rows ``known`` for the quarter-hours of each delivery day itself."""
    wide = expand_quarter_hours(known).pivot(
        index=["day", "ts_utc"], columns="series_id", values="value"
    )
    index = pd.MultiIndex.from_arrays([grid["day"], grid["ts_utc"]])
    values = wide.reindex(columns=list(series)).reindex(index).set_axis(grid.index)
    return values.astype(np.float64), latest_used(known, before_day=False)


def _own_values(
    snapshot: Snapshot, days: list[date], series: Sequence[str], grid: pd.DataFrame
) -> _Built:
    """Read ``series`` and return their values for the quarter-hours of each delivery day."""
    return _spread(read_known_at_issue(snapshot, series, days), series, grid)


def _price_columns(snapshot: Snapshot, days: list[date], grid: pd.DataFrame) -> _Built:
    """Return the price lags and the daily statistics of D-1 and of the week before."""
    known = read_known_at_issue(snapshot, [PRICE], days, days_back=PRICE_DAYS_BACK)
    by_day = dict(iter(expand_quarter_hours(known).groupby("day")))
    values = np.full((len(days), SLOTS_PER_DAY, len(PRICE_COLUMNS)), np.nan)
    for i, day in enumerate(days):
        rows = by_day.get(day)
        prices = None if rows is None else rows.set_index("ts_utc")["value"]
        week = [slots_or_nan(prices, day - timedelta(days=back)) for back in range(1, 8)]
        yesterday = week[0]
        values[i, :, 0], values[i, :, 1], values[i, :, 2] = week[0], week[1], week[6]
        values[i, :, 3], values[i, :, 4] = yesterday.mean(), yesterday.min()
        values[i, :, 5], values[i, :, 6] = yesterday.max(), np.mean(week)
    return _by_slot(values, grid, days, PRICE_COLUMNS), latest_used(known, before_day=True)


def _calendar_columns(days: list[date], grid: pd.DataFrame) -> pd.DataFrame:
    """Return the weekday, the Greek public holiday flag and the day of the year as a cycle."""
    greek = holidays.country_holidays("GR", years=sorted({day.year for day in days}))
    angle = np.array([2 * np.pi * day.timetuple().tm_yday / YEAR_DAYS for day in days])
    values = np.zeros((len(days), len(WEEKDAY_COLUMNS) + 3))
    for i, day in enumerate(days):
        values[i, day.weekday()] = 1.0
    values[:, 7] = [float(day in greek) for day in days]
    values[:, 8], values[:, 9] = np.sin(angle), np.cos(angle)
    flat = values[_positions(grid, days)]
    return pd.DataFrame(
        flat, columns=[*WEEKDAY_COLUMNS, "holiday", "doy_sin", "doy_cos"], index=grid.index
    )


# The forecast file series of the load and of the RES, and their copy in the requirements file.
FORECAST_PAIRS: Final = {
    admie.LOAD_FORECAST_SERIES: admie.LOAD_ISP_SERIES,
    admie.RES_FORECAST_SERIES: admie.RES_ISP_SERIES,
}


def choose_forecast_rows(known: pd.DataFrame) -> pd.DataFrame:
    """Return the load and RES forecast rows to use, with the ISP copy renamed to the file series.

    A day uses the forecast file of a series if it has any of it known at its issue time, and
    otherwise the copy in the requirements file. Never a mix within a day. The ISP rows of a
    day that uses the file are dropped, so they do not count for ``available_at`` either.
    ``known`` holds the rows of every series of ``FORECAST_PAIRS``, and ``day`` is the day that
    uses them.
    """
    unused = pd.Series(False, index=known.index)
    for series, isp in FORECAST_PAIRS.items():
        file_days = known.loc[known["series_id"] == series, "day"].unique()
        unused |= (known["series_id"] == isp) & known["day"].isin(file_days)
    kept = known.loc[~unused]
    return kept.assign(
        series_id=kept["series_id"].replace(
            dict(zip(FORECAST_PAIRS.values(), FORECAST_PAIRS, strict=True))
        )
    )


def _forecasts(snapshot: Snapshot, days: list[date], grid: pd.DataFrame) -> _Built:
    """Return the load and RES forecasts of the day, from the ISP copy where the file is missing."""
    known = read_known_at_issue(snapshot, [*FORECAST_PAIRS, *FORECAST_PAIRS.values()], days)
    return _spread(choose_forecast_rows(known), list(FORECAST_PAIRS), grid)


def _base(snapshot: Snapshot, days: list[date], grid: pd.DataFrame) -> _Built:
    """Return the price lags, the load and RES forecasts of the day and the calendar."""
    prices, price_latest = _price_columns(snapshot, days, grid)
    forecasts, forecast_latest = _forecasts(snapshot, days, grid)
    load = forecasts[admie.LOAD_FORECAST_SERIES].rename("load_forecast")
    res = forecasts[admie.RES_FORECAST_SERIES].rename("res_forecast")
    columns = pd.concat(
        [prices, load, res, (load - res).rename("net_load"), _calendar_columns(days, grid)], axis=1
    )
    latest = pd.concat([price_latest, forecast_latest], axis=1).max(axis=1)
    return columns[list(GROUPS["base"].columns)], latest


def _weather(snapshot: Snapshot, days: list[date], grid: pd.DataFrame) -> _Built:
    """Return the mean over the cities of each weather variable for the interval of the day."""
    values, latest = _own_values(snapshot, days, GROUPS["weather"].series, grid)
    columns = {
        variable: values[
            [openmeteo.series_id(city.name, variable) for city in openmeteo.CITIES]
        ].mean(axis=1, skipna=False)
        for variable in openmeteo.VARIABLES
    }
    return pd.DataFrame(columns, index=grid.index), latest


def _henex(snapshot: Snapshot, days: list[date], grid: pd.DataFrame) -> _Built:
    """Return the HEnEx volumes and net imports at the same slot on D-1."""
    series = GROUPS["henex"].series
    known = read_known_at_issue(snapshot, series, days, days_back=1)
    by_day = dict(iter(expand_quarter_hours(known).groupby("day")))
    values = np.full((len(days), SLOTS_PER_DAY, len(series)), np.nan)
    for i, day in enumerate(days):
        rows = by_day.get(day)
        if rows is None:
            continue
        wide = rows.pivot(index="ts_utc", columns="series_id", values="value")
        for j, name in enumerate(series):
            values[i, :, j] = slots_or_nan(wide.get(name), day - timedelta(days=1))
    return _by_slot(values, grid, days, series), latest_used(known, before_day=True)


def _requirements(snapshot: Snapshot, days: list[date], grid: pd.DataFrame) -> _Built:
    """Return the ADMIE requirements of the day, for its own quarter-hour."""
    return _own_values(snapshot, days, GROUPS["requirements"].series, grid)


def _availability(snapshot: Snapshot, days: list[date], grid: pd.DataFrame) -> _Built:
    """Return the ADMIE availability per fuel of the day, constant over the day.

    Each is one row for the whole day, which ``expand_quarter_hours`` repeats for each quarter-hour.
    """
    return _own_values(snapshot, days, GROUPS["availability"].series, grid)


_BUILDERS: Final[dict[str, _Builder]] = {
    "base": _base,
    "weather": _weather,
    "henex": _henex,
    "requirements": _requirements,
    "availability": _availability,
}


def build_features(snapshot: Snapshot, days: list[date], groups: Sequence[str]) -> pd.DataFrame:
    """Return the features of every real quarter-hour of ``days``, as known at its issue time.

    Columns: ``day``, ``ts_utc``, ``slot`` (the Brussels wall-clock quarter-hour, 0 to 95),
    ``available_at`` (the latest ``available_at`` of the inputs the day used, NaT if it used
    none), then the columns of ``groups``. A missing input is NaN.
    """
    grid = _grid(days)
    parts: list[pd.DataFrame] = []
    latest: list[pd.Series] = []
    for name in GROUPS:
        if name in groups:
            columns, used = _BUILDERS[name](snapshot, days, grid)
            parts.append(columns)
            latest.append(used)
    per_day = (
        pd.concat(latest, axis=1).max(axis=1)
        if latest
        else pd.Series(pd.NaT, index=days, dtype="datetime64[ns, UTC]")
    )
    grid["available_at"] = pd.to_datetime(
        per_day.reindex(grid["day"]).set_axis(grid.index), utc=True
    )
    return pd.concat([grid[["day", "ts_utc", "slot", "available_at"]], *parts], axis=1)


def training_targets(snapshot: Snapshot, days: list[date]) -> pd.Series:
    """Return the price of each quarter-hour of ``days``, known at the issue time of the next day.

    That is never later than the issue time of any day that a model trained on it forecasts, so no
    target leaks. A quarter-hour that was not known is absent. The index is ``ts_utc``.
    """
    next_days = [day + timedelta(days=1) for day in days]
    known = read_known_at_issue(snapshot, [PRICE], next_days, days_back=1)
    day_of = {day + timedelta(days=1): day for day in days}
    own = known["ts_utc"].dt.tz_convert(MARKET_TZ).dt.date == known["day"].map(day_of)
    prices = expand_quarter_hours(known[own].reset_index(drop=True))
    return prices.set_index("ts_utc")["value"].astype(np.float64)
