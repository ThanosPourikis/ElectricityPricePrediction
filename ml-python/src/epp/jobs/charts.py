"""Build the chart files of the website: the market series and the errors of each backtest model.

Prices, volumes and borders are HEnEx data (DEC-056): without ``with_actuals`` none of them is in a
document. Every array is columnar, a missing value is null, and hourly values are repeated over
their quarter-hours.
"""

from collections.abc import Sequence
from datetime import date, datetime, timedelta
from typing import Final, NotRequired, TypedDict

import pandas as pd

from epp.backtest.baselines import MODELS as PRICE_COPIES
from epp.backtest.leaderboard import LeaderboardError, RecordedRun, recorded_actuals
from epp.backtest.metrics import REFERENCE, UNSEEN_START, model_names, scored_errors
from epp.backtest.regimes import HISTORY_DAYS, NEGATIVE, ORDINARY, SPIKE, price_regimes
from epp.backtest.run import NoScoredDaysError
from epp.ingest import admie, henex, openmeteo
from epp.slots import expand_quarter_hours, intervals
from epp.store.observations import (
    Connection,
    Snapshot,
    newest_timestamp,
    read_as_of,
    read_known_at_issue,
)
from epp.timegrid import ISSUE_TZ, MARKET_TZ, day_bounds, days_between

# The delivery days of market-recent.json.
CHART_DAYS = 60
# The first delivery day of market-daily.json: the first full month of the HEnEx results.
DAILY_START = date(2020, 11, 1)
_SCHEMA_VERSION = 1
_PRICE_DECIMALS = 2
_DECIMALS = 1
_HOURS = range(24)
_LOAD: Final = henex.LOAD_SERIES

# Per series id its label, unit and group.
_HENEX: Final = {
    henex.SERIES_ID: ("Day-ahead price", "EUR/MWh", "price"),
    _LOAD: ("Day-ahead load", "MW", "load"),
    "henex.volume.natural_gas": ("Natural gas", "MW", "mix"),
    "henex.volume.lignite": ("Lignite", "MW", "mix"),
    "henex.volume.hydro": ("Big hydro", "MW", "mix"),
    "henex.volume.res": ("Renewables", "MW", "mix"),
    "henex.volume.storage": ("Batteries", "MW", "mix"),
    "henex.volume.crete_conventional": ("Crete conventional", "MW", "mix"),
    "henex.volume.other": ("Other", "MW", "mix"),
    "henex.net_import.al": ("Albania", "MW", "border"),
    "henex.net_import.bg": ("Bulgaria", "MW", "border"),
    "henex.net_import.it": ("Italy", "MW", "border"),
    "henex.net_import.mk": ("North Macedonia", "MW", "border"),
    "henex.net_import.tr": ("Turkey", "MW", "border"),
}
# Inputs of the forecasts: shown as known at the issue time of each delivery day.
_AT_ISSUE: Final = {
    admie.LOAD_FORECAST_SERIES: ("Load forecast", "MW", "load"),
    admie.RES_FORECAST_SERIES: ("RES forecast", "MW", "forecast"),
    admie.LOAD_ISP_SERIES: ("ISP load forecast", "MW", "forecast"),
    admie.RES_ISP_SERIES: ("ISP RES forecast", "MW", "forecast"),
    **{
        openmeteo.series_id(city.name, variable): (f"{label}, {city.name.title()}", unit, "weather")
        for city in openmeteo.CITIES
        for variable, label, unit in (
            ("temperature_2m", "Temperature", "degC"),
            ("wind_speed_10m", "Wind speed", "m/s"),
            ("cloud_cover", "Cloud cover", "%"),
            ("shortwave_radiation", "Solar radiation", "W/m2"),
        )
    },
}
_SYSTEM: Final = {
    admie.MANDATORY_HYDRO_SERIES: ("Mandatory hydro", "MW", "system"),
    admie.COMMISSIONING_SERIES: ("Units in commissioning", "MW", "system"),
    admie.RESERVE_UP_SERIES: ("Upward reserve", "MW", "system"),
    admie.RESERVE_DOWN_SERIES: ("Downward reserve", "MW", "system"),
}

# A JSON number or null. A whole number is an int, which is written without ".0".
type Values = list[float | int | None]


class Series(TypedDict):
    label: str
    unit: str
    group: str
    values: Values


class MarketRecent(TypedDict):
    schema_version: int
    generated_at: str
    ts: list[str]
    series: dict[str, Series]


class DailyPrice(TypedDict):
    open: Values
    high: Values
    low: Values
    close: Values
    mean: Values
    non_positive: Values


class MarketDaily(TypedDict):
    schema_version: int
    generated_at: str
    days: list[str]
    price: DailyPrice
    series: dict[str, Series]
    price_by_hour: list[Values]


class ModelForecasts(TypedDict):
    schema_version: int
    generated_at: str
    model: str
    ts: list[str]
    p10: Values
    p50: Values
    p90: Values
    actual: NotRequired[Values]


class Errors(TypedDict):
    mae_by_hour: Values
    coverage_by_hour: Values
    mae_by_month: Values
    mae_by_regime: Values


class Window(TypedDict):
    start: str
    end: str
    days: int


class ModelErrors(TypedDict):
    schema_version: int
    generated_at: str
    window: Window
    hours: list[int]
    months: list[str]
    regimes: list[str]
    models: dict[str, Errors]


def _numbers(values: pd.Series, decimals: int) -> Values:
    """Return ``values`` rounded, with null for a missing one."""
    result: Values = []
    for value in values.to_numpy(dtype=float).round(decimals).tolist():
        if value != value:  # noqa: PLR0124 (NaN is the only value unequal to itself)
            result.append(None)
        else:
            # ``int`` also turns -0.0 into 0.
            result.append(int(value) if value.is_integer() else value)
    return result


def _stamps(stamps: pd.DatetimeIndex) -> list[str]:
    return [str(stamp) for stamp in stamps.tz_convert("UTC").strftime("%Y-%m-%dT%H:%M:%SZ")]


def _quarter_hours(frame: pd.DataFrame) -> dict[str, pd.Series]:
    """Return per series its values every 15 minutes, indexed by ``ts_utc``."""
    frame = expand_quarter_hours(frame.reset_index(drop=True))
    return {
        str(series_id): part.set_index("ts_utc")["value"].astype(float)
        for series_id, part in frame.groupby("series_id")
    }


def _latest(
    conn: Connection, series_ids: Sequence[str], days: Sequence[date], now: datetime
) -> dict[str, pd.Series]:
    """Return the values of ``series_ids`` over ``days`` as known at ``now``."""
    start = day_bounds(days[0], MARKET_TZ)[0]
    end = day_bounds(days[-1], MARKET_TZ)[1]
    values: dict[str, pd.Series] = {}
    # One series at a time: years of all of them at once take a lot of memory.
    for series_id in series_ids:
        rows = read_as_of(Snapshot(conn, now), [series_id], start, end, now)
        frame = pd.DataFrame(
            [(row.series_id, row.ts_utc, row.value, row.resolution_minutes) for row in rows],
            columns=["series_id", "ts_utc", "value", "resolution_minutes"],
        )
        frame["ts_utc"] = pd.to_datetime(frame["ts_utc"], utc=True)
        values.update(_quarter_hours(frame))
    return values


def _last_day(conn: Connection, series_ids: Sequence[str]) -> date | None:
    """Return the newest delivery day with a value of any of ``series_ids``."""
    newest = newest_timestamp(conn, series_ids)
    return None if newest is None else newest.astimezone(MARKET_TZ).date()


def _series(
    names: dict[str, tuple[str, str, str]], values: dict[str, pd.Series], index: pd.Index
) -> dict[str, Series]:
    """Return the block of each series of ``names`` over ``index``."""
    empty = pd.Series(dtype=float)
    return {
        series_id: {
            "label": label,
            "unit": unit,
            "group": group,
            "values": _numbers(
                values.get(series_id, empty).reindex(index),
                _PRICE_DECIMALS if group == "price" else _DECIMALS,
            ),
        }
        for series_id, (label, unit, group) in names.items()
    }


def market_recent(
    conn: Connection, now: datetime, generated_at: str, *, with_actuals: bool
) -> MarketRecent:
    """Return every series of the last ``CHART_DAYS`` days with data, every 15 minutes."""
    measured = {**(_HENEX if with_actuals else {}), **_SYSTEM}
    names = {**measured, **_AT_ISSUE}
    # The weather runs reach further than the rest, so they do not decide the last day.
    last = _last_day(conn, [key for key, (_, _, group) in names.items() if group != "weather"])
    stamps = pd.DatetimeIndex([], tz="UTC")
    values: dict[str, pd.Series] = {}
    if last is not None:
        days = days_between(last - timedelta(days=CHART_DAYS - 1), last + timedelta(days=1))
        stamps = pd.DatetimeIndex(intervals(days[0]).append([intervals(d) for d in days[1:]]))
        values = _latest(conn, list(measured), days, now)
        known = read_known_at_issue(Snapshot(conn, now), list(_AT_ISSUE), days)
        values.update(_quarter_hours(known))
    return {
        "schema_version": _SCHEMA_VERSION,
        "generated_at": generated_at,
        "ts": _stamps(stamps),
        "series": _series(names, values, stamps),
    }


def _delivery_days(series: pd.Series) -> pd.Index:
    """Return the delivery day of each value of a series indexed by ``ts_utc``."""
    return pd.DatetimeIndex(series.index).tz_convert(MARKET_TZ).strftime("%Y-%m-%d")


def market_daily(conn: Connection, now: datetime, generated_at: str) -> MarketDaily:
    """Return one row per delivery day from ``DAILY_START``. All of it is HEnEx data."""
    last = _last_day(conn, [henex.SERIES_ID])
    days: list[date] = []
    values: dict[str, pd.Series] = {}
    if last is not None and last >= DAILY_START:
        days = days_between(DAILY_START, last + timedelta(days=1))
        values = _latest(conn, list(_HENEX), days, now)
    labels = pd.Index([day.isoformat() for day in days])

    empty = pd.Series(index=pd.DatetimeIndex([], tz="UTC"), dtype=float)
    price = values.pop(henex.SERIES_ID, empty).sort_index()
    by_day = price.groupby(_delivery_days(price))

    def column(numbers: pd.Series, decimals: int = _PRICE_DECIMALS) -> Values:
        return _numbers(numbers.reindex(labels), decimals)

    local = pd.DatetimeIndex(price.index).tz_convert(MARKET_TZ)
    # The autumn hour that occurs twice is the mean of both, the spring hour has no value.
    by_hour = (
        price.groupby([_delivery_days(price), local.hour])
        .mean()
        .unstack()
        .reindex(index=labels, columns=list(_HOURS))
    )
    means = {key: part.groupby(_delivery_days(part)).mean() for key, part in values.items()}
    return {
        "schema_version": _SCHEMA_VERSION,
        "generated_at": generated_at,
        "days": [str(label) for label in labels],
        "price": {
            "open": column(by_day.first()),
            "high": column(by_day.max()),
            "low": column(by_day.min()),
            "close": column(by_day.last()),
            "mean": column(by_day.mean()),
            "non_positive": column(
                (price <= 0).astype(float).groupby(_delivery_days(price)).sum(), 0
            ),
        },
        "series": _series(
            {key: names for key, names in _HENEX.items() if key != henex.SERIES_ID}, means, labels
        ),
        "price_by_hour": [
            _numbers(pd.Series(row), _PRICE_DECIMALS) for row in by_hour.to_numpy(dtype=float)
        ],
    }


def _fallback_days(runs: Sequence[RecordedRun], name: str) -> set[str]:
    """Return the days on which the forecast of ``name`` is the fallback, a copy of prices.

    A run records no list of them: they are the days on which the forecast of the model is that of
    ``epf_naive`` in every quarter-hour.
    """
    days: set[str] = set()
    for run in runs:
        frame = run.forecasts
        if name not in frame.columns:
            continue
        if REFERENCE not in frame.columns:
            msg = (
                f"{run.folder} has no {REFERENCE} column, so the fallback days of {name} (copies "
                "of prices) cannot be found"
            )
            raise LeaderboardError(msg)
        copied = (frame[name] == frame[REFERENCE]).groupby(frame["day"]).all()
        days.update(str(day) for day in copied[copied].index)
    return days


def model_files(
    conn: Connection,
    runs: Sequence[RecordedRun],
    forecasts: pd.DataFrame,
    generated_at: str,
    *,
    with_actuals: bool,
) -> list[ModelForecasts]:
    """Return the forecasts of each model of the merged ``forecasts`` of ``runs``.

    Without ``with_actuals`` there is no actual price, no model that is a copy of prices, and no
    forecast or band on the fallback days of a model. An average leaves out the members that fell
    back, so it has a copy only on the days on which all of them did.
    """
    stamps = pd.DatetimeIndex(forecasts["ts_utc"])
    actual = recorded_actuals(conn, runs, forecasts).reindex(stamps) if with_actuals else None
    documents: list[ModelForecasts] = []
    for name in model_names(forecasts):
        if name in PRICE_COPIES and not with_actuals:
            continue
        shown = forecasts
        if not with_actuals:
            columns = [f"{name}_p10", name, f"{name}_p90"]
            shown = forecasts[columns].mask(forecasts["day"].isin(_fallback_days(runs, name)))
        document: ModelForecasts = {
            "schema_version": _SCHEMA_VERSION,
            "generated_at": generated_at,
            "model": name,
            "ts": _stamps(stamps),
            "p10": _numbers(shown[f"{name}_p10"], _PRICE_DECIMALS),
            "p50": _numbers(shown[name], _PRICE_DECIMALS),
            "p90": _numbers(shown[f"{name}_p90"], _PRICE_DECIMALS),
        }
        if actual is not None:
            document["actual"] = _numbers(actual, _PRICE_DECIMALS)
        documents.append(document)
    return documents


def model_errors(
    conn: Connection, runs: Sequence[RecordedRun], forecasts: pd.DataFrame, generated_at: str
) -> ModelErrors:
    """Return the errors of each model on the days ``leaderboard.json`` scores."""
    forecasts = forecasts[pd.to_datetime(forecasts["day"]) >= UNSEEN_START].reset_index(drop=True)
    if forecasts.empty:
        msg = f"the runs have no common day from {UNSEEN_START:%Y-%m-%d} on"
        raise NoScoredDaysError(msg)
    # The spike threshold of a day needs the prices of the year before it.
    actual = recorded_actuals(conn, runs, forecasts, days_before=HISTORY_DAYS)
    scored = scored_errors(forecasts, actual)
    if scored.empty:
        msg = "no common day of the runs has its actual prices"
        raise NoScoredDaysError(msg)
    frame = forecasts[forecasts["day"].isin(set(scored["day"]))].reset_index(drop=True)
    hour = pd.DatetimeIndex(scored["ts_utc"]).tz_convert(ISSUE_TZ).hour
    month = scored["day"].astype(str).str.slice(0, 7)
    months = sorted(set(month))
    regimes = [NEGATIVE, ORDINARY, SPIKE]
    regime = price_regimes(frame, actual)
    price = frame["ts_utc"].map(actual)
    models: dict[str, Errors] = {}
    for name in model_names(forecasts):
        error = scored[name].abs()
        inside = (price >= frame[f"{name}_p10"]) & (price <= frame[f"{name}_p90"])
        models[name] = {
            "mae_by_hour": _numbers(
                error.groupby(hour).mean().reindex(list(_HOURS)), _PRICE_DECIMALS
            ),
            "coverage_by_hour": _numbers(
                (100.0 * inside).groupby(hour).mean().reindex(list(_HOURS)), _DECIMALS
            ),
            "mae_by_month": _numbers(error.groupby(month).mean().reindex(months), _PRICE_DECIMALS),
            "mae_by_regime": _numbers(
                error.groupby(regime).mean().reindex(regimes), _PRICE_DECIMALS
            ),
        }
    days = sorted(str(day) for day in set(scored["day"]))
    return {
        "schema_version": _SCHEMA_VERSION,
        "generated_at": generated_at,
        "window": {
            "start": days[0],
            "end": (date.fromisoformat(days[-1]) + timedelta(days=1)).isoformat(),
            "days": len(days),
        },
        "hours": list(_HOURS),
        "months": months,
        "regimes": regimes,
        "models": models,
    }
