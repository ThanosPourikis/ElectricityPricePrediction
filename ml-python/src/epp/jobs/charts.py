"""Build the chart files of the website: the market series, and each backtest model's forecasts
and errors.

Prices, volumes and borders are HEnEx data (DEC-056): without ``with_actuals`` none of them is in a
document. Every array is columnar, a missing value is null, and hourly values are repeated over
their quarter-hours.
"""

import json
import re
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from itertools import combinations
from pathlib import Path
from typing import Final, NotRequired, TypedDict

import pandas as pd

from epp.backtest.baselines import MODELS as PRICE_COPIES
from epp.backtest.leaderboard import (
    LeaderboardError,
    RecordedRun,
    check_agreement,
    recorded_actuals,
)
from epp.backtest.metrics import REFERENCE, UNSEEN_START, model_names, scored_errors
from epp.backtest.regimes import HISTORY_DAYS, NEGATIVE, ORDINARY, SPIKE, price_regimes
from epp.backtest.run import NoScoredDaysError
from epp.ingest import admie, henex, openmeteo
from epp.models import SPECS
from epp.models.average import AverageSpec
from epp.models.chronos import ChronosSpec
from epp.models.tabpfn import TabpfnSpec
from epp.slots import expand_quarter_hours, intervals
from epp.store.observations import (
    Connection,
    Snapshot,
    read_as_of,
    read_known_at_issue,
    time_span,
)
from epp.timegrid import ISSUE_TZ, MARKET_TZ, day_bounds, days_between

# The delivery days of market-recent.json.
CHART_DAYS = 60
# A month with a day this recent can still change, so its file is written again.
OPEN_DAYS = 7
MONTH_FILE = re.compile(r"market-\d{4}-\d{2}")
# The first delivery day of market-daily.json and of the month files: the first full month of the
# HEnEx results.
DAILY_START = date(2020, 11, 1)
_SCHEMA_VERSION = 1
_PRICE_DECIMALS = 2
_STEP_MINUTES = 15
_FUELS: Final = {
    admie.LIGNITE_SERIES: "lignite",
    admie.GAS_SERIES: "gas",
    admie.HYDRO_SERIES: "hydro",
}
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
# The available capacity of the units, one value per day. A new series is one line here.
_AVAILABILITY: Final = {
    admie.LIGNITE_SERIES: ("Lignite available", "MW", "availability"),
    admie.GAS_SERIES: ("Natural gas available", "MW", "availability"),
    admie.HYDRO_SERIES: ("Hydro available", "MW", "availability"),
}
# Inputs of the forecasts: shown as known at the issue time of each delivery day.
_AT_ISSUE: Final = {
    admie.LOAD_FORECAST_SERIES: ("Load forecast", "MW", "load"),
    admie.RES_FORECAST_SERIES: ("RES forecast", "MW", "forecast"),
    admie.LOAD_ISP_SERIES: ("ISP load forecast", "MW", "forecast"),
    admie.RES_ISP_SERIES: ("ISP RES forecast", "MW", "forecast"),
    **_AVAILABILITY,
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


class MarketMonths(TypedDict):
    schema_version: int
    generated_at: str
    months: list[str]


class Plant(TypedDict):
    label: str
    fuel: str
    max: float | int
    values: Values


class Plants(TypedDict):
    schema_version: int
    generated_at: str
    days: list[str]
    plants: dict[str, Plant]


class RunInfo(TypedDict):
    name: str
    data_cutoff: str


class ModelForecasts(TypedDict):
    schema_version: int
    generated_at: str
    model: str
    year: int
    run: RunInfo
    start: str
    step_minutes: int
    p10: Values
    p50: Values
    p90: Values
    actual: NotRequired[Values]


class ModelDays(TypedDict):
    first_day: str
    last_day: str
    years: list[int]
    missing_days: list[str]
    unseen_from: str | None


class ModelsIndex(TypedDict):
    schema_version: int
    generated_at: str
    models: dict[str, ModelDays]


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


def _span(conn: Connection, series_ids: Sequence[str]) -> tuple[date, date] | None:
    """Return the oldest and newest delivery day with a value of any of ``series_ids``."""
    span = time_span(conn, series_ids)
    if span is None:
        return None
    first, last = (stamp.astimezone(MARKET_TZ).date() for stamp in span)
    return first, last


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


def _market_names(*, with_actuals: bool) -> dict[str, tuple[str, str, str]]:
    return {**(_HENEX if with_actuals else {}), **_SYSTEM, **_AT_ISSUE}


def _market_span(conn: Connection, *, with_actuals: bool) -> tuple[date, date] | None:
    # The weather runs reach further than the rest, so they do not decide the last day.
    names = _market_names(with_actuals=with_actuals)
    return _span(conn, [key for key, (_, _, group) in names.items() if group != "weather"])


def _market(
    conn: Connection,
    days: Sequence[date],
    now: datetime,
    generated_at: str,
    *,
    with_actuals: bool,
) -> MarketRecent:
    """Return every series over ``days``, every 15 minutes."""
    names = _market_names(with_actuals=with_actuals)
    stamps = pd.DatetimeIndex([], tz="UTC")
    values: dict[str, pd.Series] = {}
    if days:
        stamps = pd.DatetimeIndex(intervals(days[0]).append([intervals(d) for d in days[1:]]))
        values = _latest(conn, [key for key in names if key not in _AT_ISSUE], days, now)
        known = read_known_at_issue(Snapshot(conn, now), list(_AT_ISSUE), days)
        values.update(_quarter_hours(known))
    return {
        "schema_version": _SCHEMA_VERSION,
        "generated_at": generated_at,
        "ts": _stamps(stamps),
        "series": _series(names, values, stamps),
    }


def market_recent(
    conn: Connection, now: datetime, generated_at: str, *, with_actuals: bool
) -> MarketRecent:
    """Return every series of the last ``CHART_DAYS`` days with data."""
    span = _market_span(conn, with_actuals=with_actuals)
    days: list[date] = []
    if span is not None:
        last = span[1]
        days = days_between(last - timedelta(days=CHART_DAYS - 1), last + timedelta(days=1))
    return _market(conn, days, now, generated_at, with_actuals=with_actuals)


def _is_complete(path: Path, series_ids: set[str], quarter_hours: int) -> bool:
    """Return whether the month file at ``path`` has these series over all of these intervals.

    A file with other series (made with or without the actual prices, or before a series was
    added), or one that ends early, is not.
    """
    try:
        document: object = json.loads(path.read_text("utf-8"))
    except OSError, ValueError:
        return False
    if not isinstance(document, dict):
        return False
    series, ts = document.get("series"), document.get("ts")
    return (
        isinstance(series, dict)
        and isinstance(ts, list)
        and set(series) == series_ids
        and len(ts) == quarter_hours
    )


def market_months(  # noqa: PLR0913 (what decides which months are written)
    conn: Connection,
    directory: Path,
    now: datetime,
    generated_at: str,
    *,
    with_actuals: bool,
    all_months: bool,
) -> tuple[MarketMonths, dict[str, MarketRecent]]:
    """Return the index of the months with data, and per file name the months to write.

    A month is written when it can still change (it has a day of the last ``OPEN_DAYS``, or
    later), when ``directory`` has no complete file of it, or always with ``all_months``.
    """
    months: list[str] = []
    documents: dict[str, MarketRecent] = {}
    span = _market_span(conn, with_actuals=with_actuals)
    if span is not None:
        oldest, last = span
        series_ids = set(_market_names(with_actuals=with_actuals))
        still_open = now.astimezone(MARKET_TZ).date() - timedelta(days=OPEN_DAYS)
        first = max(oldest, DAILY_START).replace(day=1)
        while first <= last:
            following = (first + timedelta(days=32)).replace(day=1)
            days = days_between(first, min(following, last + timedelta(days=1)))
            month = f"{first:%Y-%m}"
            months.append(month)
            name = f"market-{month}"
            quarter_hours = sum(len(intervals(day)) for day in days)
            if (
                all_months
                or following > still_open
                or not _is_complete(directory / f"{name}.json", series_ids, quarter_hours)
            ):
                documents[name] = _market(conn, days, now, generated_at, with_actuals=with_actuals)
            first = following
    index: MarketMonths = {
        "schema_version": _SCHEMA_VERSION,
        "generated_at": generated_at,
        "months": months,
    }
    return index, documents


def plants(conn: Connection, now: datetime, generated_at: str) -> Plants:
    """Return the available capacity of each unit per delivery day, as known at its issue time."""
    days: list[date] = []
    values = pd.DataFrame()
    span = _span(conn, admie.UNIT_SERIES)
    if span is not None:
        asked = days_between(span[0], span[1] + timedelta(days=1))
        known = read_known_at_issue(Snapshot(conn, now), admie.UNIT_SERIES, asked)
        if not known.empty:
            values = known.pivot_table(index="day", columns="series_id", values="value")
            days = days_between(min(values.index), max(values.index) + timedelta(days=1))
            values = values.reindex(days)
    found: dict[str, Plant] = {}
    for unit, fuel_series in admie.FUEL_BY_UNIT.items():
        series_id = admie.unit_series_id(unit)
        if series_id not in values.columns:
            continue
        column = _numbers(values[series_id], _DECIMALS)
        found[unit.lower()] = {
            "label": unit,
            "fuel": _FUELS[fuel_series],
            "max": max(value for value in column if value is not None),
            "values": column,
        }
    return {
        "schema_version": _SCHEMA_VERSION,
        "generated_at": generated_at,
        "days": [day.isoformat() for day in days],
        "plants": found,
    }


def _delivery_days(series: pd.Series) -> pd.Index:
    """Return the delivery day of each value of a series indexed by ``ts_utc``."""
    return pd.DatetimeIndex(series.index).tz_convert(MARKET_TZ).strftime("%Y-%m-%d")


def market_daily(conn: Connection, now: datetime, generated_at: str) -> MarketDaily:
    """Return one row per delivery day from ``DAILY_START``. All of it is HEnEx data."""
    span = _span(conn, [henex.SERIES_ID])
    days: list[date] = []
    values: dict[str, pd.Series] = {}
    if span is not None and span[1] >= DAILY_START:
        days = days_between(DAILY_START, span[1] + timedelta(days=1))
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


def _fallback_days(run: RecordedRun, name: str) -> set[str]:
    """Return the days on which the forecast of ``name`` is the fallback, a copy of prices.

    A run records no list of them: they are the days on which the forecast of the model is that of
    ``epf_naive`` in every quarter-hour.
    """
    frame = run.forecasts
    if REFERENCE not in frame.columns:
        msg = (
            f"{run.folder} has no {REFERENCE} column, so the fallback days of {name} (copies of "
            "prices) cannot be found"
        )
        raise LeaderboardError(msg)
    copied = (frame[name] == frame[REFERENCE]).groupby(frame["day"]).all()
    return {str(day) for day in copied[copied].index}


def _year_days(run: RecordedRun) -> dict[int, set[str]]:
    days: dict[int, set[str]] = {}
    for day in run.forecasts["day"].unique():
        days.setdefault(int(str(day)[:4]), set()).add(str(day))
    return days


def _sources(
    runs: Sequence[RecordedRun], history: Sequence[RecordedRun]
) -> dict[str, dict[int, RecordedRun]]:
    """Return per model and year the run its file is made from.

    A year that a leaderboard run has of a model comes from the first such run, so the file matches
    the scores. Other years come from the history runs. Runs that do not settle this are refused.
    """
    for first, second in combinations(history, 2):
        check_agreement(first, second)
    sources: dict[str, dict[int, RecordedRun]] = {}
    for run in history:
        for name in model_names(run.forecasts):
            for year, days in _year_days(run).items():
                other = sources.setdefault(name, {}).setdefault(year, run)
                if _year_days(other)[year] != days:
                    msg = (
                        f"{other.folder} and {run.folder} are both history runs of {name} with "
                        f"other days in {year}: pass one of them"
                    )
                    raise LeaderboardError(msg)
    chosen: dict[str, dict[int, RecordedRun]] = {}
    for run in runs:
        for name in model_names(run.forecasts):
            for year in _year_days(run):
                chosen.setdefault(name, {}).setdefault(year, run)
    for name, years in chosen.items():
        for year, run in years.items():
            older = sources.setdefault(name, {}).get(year)
            if older is not None and not _year_days(older)[year] <= _year_days(run)[year]:
                msg = (
                    f"the history run {older.folder} has days of {name} in {year} that the "
                    f"leaderboard run {run.folder} has not"
                )
                raise LeaderboardError(msg)
            sources[name][year] = run
    return sources


def _unseen_from(name: str) -> str | None:
    """Return the first day the weights of the model cannot have seen, if it is pretrained."""
    pretrained = isinstance(SPECS.get(name), ChronosSpec | TabpfnSpec | AverageSpec)
    return f"{UNSEEN_START:%Y-%m-%d}" if pretrained else None


def model_files(
    conn: Connection,
    runs: Sequence[RecordedRun],
    history: Sequence[RecordedRun],
    generated_at: str,
    *,
    with_actuals: bool,
) -> tuple[ModelsIndex, dict[str, ModelForecasts]]:
    """Return the index of the models, and per file name the forecasts of a model in a year.

    ``runs`` are the runs of the leaderboard, ``history`` longer ones for the years they do not
    cover. Without ``with_actuals`` there is no actual price, no model that is a copy of prices,
    and no forecast or band on the fallback days of a model. An average leaves out the members that
    fell back, so it has a copy only on the days on which all of them did.
    """
    actuals: dict[Path, pd.Series] = {}
    documents: dict[str, ModelForecasts] = {}
    models: dict[str, ModelDays] = {}
    for name, years in sorted(_sources(runs, history).items()):
        if name in PRICE_COPIES and not with_actuals:
            continue
        columns = [f"{name}_p10", name, f"{name}_p90"]
        present: set[str] = set()
        covered: set[str] = set()
        for year, run in sorted(years.items()):
            days = _year_days(run)[year]
            covered |= days
            rows = run.forecasts[run.forecasts["day"].isin(days)].set_index("ts_utc").sort_index()
            shown = rows[columns]
            if not with_actuals:
                shown = shown.mask(rows["day"].isin(_fallback_days(run, name)))
            present |= set(rows.loc[shown[name].notna(), "day"].astype(str))
            stamps = pd.date_range(rows.index[0], rows.index[-1], freq=f"{_STEP_MINUTES}min")
            shown = shown.reindex(stamps)
            cutoff = run.cutoff.astimezone(UTC)
            document: ModelForecasts = {
                "schema_version": _SCHEMA_VERSION,
                "generated_at": generated_at,
                "model": name,
                "year": year,
                "run": {
                    "name": run.folder.name,
                    "data_cutoff": f"{cutoff:%Y-%m-%dT%H:%M:%SZ}",
                },
                "start": _stamps(stamps[:1])[0],
                "step_minutes": _STEP_MINUTES,
                "p10": _numbers(shown[columns[0]], _PRICE_DECIMALS),
                "p50": _numbers(shown[columns[1]], _PRICE_DECIMALS),
                "p90": _numbers(shown[columns[2]], _PRICE_DECIMALS),
            }
            if with_actuals:
                if run.folder not in actuals:
                    actuals[run.folder] = recorded_actuals(conn, [run], run.forecasts)
                document["actual"] = _numbers(actuals[run.folder].reindex(stamps), _PRICE_DECIMALS)
            documents[f"model-{name}-{year}"] = document
        first, last = date.fromisoformat(min(covered)), date.fromisoformat(max(covered))
        models[name] = {
            "first_day": first.isoformat(),
            "last_day": last.isoformat(),
            "years": sorted(years),
            "missing_days": [
                day.isoformat()
                for day in days_between(first, last + timedelta(days=1))
                if day.isoformat() not in present
            ],
            "unseen_from": _unseen_from(name),
        }
    index: ModelsIndex = {
        "schema_version": _SCHEMA_VERSION,
        "generated_at": generated_at,
        "models": models,
    }
    return index, documents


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
