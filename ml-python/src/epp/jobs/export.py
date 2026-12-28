"""Write the JSON files of the website from the database.

The contract is the JSON schemas in ``schemas/``. Actual prices are left out unless asked for
(HEnEx terms). That includes fallback forecasts, whose P50 is the EPF naive forecast: a copy of
the prices of an earlier day. Even when asked for, they are written for live days only: next to a
forecast made afterwards they would be a look at the holdout (DEC-021), as ``score`` refuses it.
A fallback day that is not live is left out for the same reason.

Every stored forecast of every model is written, one file per model and delivery year. The simple
rules (``yesterday``, ``last_week``, ``epf_naive``) are copies of prices, so without the actual
prices they have no file.
"""

import json
import logging
import os
import re
import tempfile
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Final, NotRequired, TypedDict

import pandas as pd
from jsonschema import Draft202012Validator

from epp.backtest.leaderboard import (
    RecordedRun,
    load_run,
    merge_runs,
    recorded_actuals,
    score_table,
)
from epp.backtest.metrics import UNSEEN_START, daily_abs_errors, model_names, scored_errors
from epp.backtest.run import NoScoredDaysError, actual_prices
from epp.errors import EppError
from epp.ingest import admie
from epp.jobs import charts
from epp.slots import intervals
from epp.store.db import consistent_read
from epp.store.forecasts import (
    StoredRun,
    read_model_forecasts,
    read_models,
    read_runs,
    read_scores,
)
from epp.store.observations import Connection, Snapshot, last_retrieved
from epp.timegrid import MARKET_TZ, day_bounds

logger = logging.getLogger(__name__)

# The model the status is about, and the site's first choice, provisional until Phase 4 ends.
SITE_MODEL = "average_full"
# The delivery days with a forecast that the status looks at for fallbacks.
STATUS_DAYS = 14
_STEP_MINUTES: Final = 15
_PRICE_DECIMALS = 2
SCHEMAS_DIR = Path(__file__).resolve().parents[4] / "schemas"
_SCHEMA_VERSION = 1
# Readable by the web server, which runs as another user.
_FILE_MODE = 0o644
_DIRECTORY_MODE = 0o755
# A model name becomes a file name.
_MODEL_NAME = re.compile(r"[a-z0-9_]+")
_MODEL_FILE = re.compile(r"model-(?P<model>[a-z0-9_]+)-\d{4}")


class ExportError(EppError):
    """A document is wrong, or cannot be written (the message names the replaced files)."""


class LiveDay(TypedDict):
    day: str
    issued_at: str
    made_at: str
    live: bool
    fallback: bool


class Live(TypedDict):
    schema_version: int
    generated_at: str
    model: str
    year: int
    start: str
    step_minutes: int
    days: list[LiveDay]
    p10: list[float | None]
    p50: list[float | None]
    p90: list[float | None]
    actual: NotRequired[list[float | None]]


class LiveEntry(TypedDict):
    first_day: str
    last_day: str
    years: list[int]


class LiveIndex(TypedDict):
    schema_version: int
    generated_at: str
    models: dict[str, LiveEntry]


class DayScore(TypedDict):
    day: str
    model: str
    mae: float
    rmae: float | None
    pinball_loss: float
    coverage: float
    fallback: bool


class Scores(TypedDict):
    schema_version: int
    generated_at: str
    scores: list[DayScore]


class Source(TypedDict):
    last_ingest_at: str | None


class Sources(TypedDict):
    henex: Source
    admie: Source
    openmeteo: Source


class Status(TypedDict):
    schema_version: int
    generated_at: str
    sources: Sources
    last_forecast_at: str | None
    fallback_days: list[str]


class Window(TypedDict):
    start: str
    end: str
    scope: str


class Row(TypedDict):
    model: str
    days: int
    mae: float
    rmse: float
    r2: float | None
    rmae: float
    pinball_loss: float
    coverage: float


class Leaderboard(TypedDict):
    schema_version: int
    generated_at: str
    window: Window
    rows: list[Row]


def _utc(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _numbers(values: pd.Series) -> list[float | None]:
    """Return ``values`` rounded, with null where one is missing."""
    return [None if pd.isna(v) else round(float(v), _PRICE_DECIMALS) for v in values]


def _checked(frame: pd.DataFrame, run: StoredRun, model: str) -> pd.DataFrame:
    """Return the values of ``run``, indexed by time, after checking the day."""
    values = frame[frame["run_id"] == run.run_id].set_index("ts_utc")
    stamps = pd.DatetimeIndex(values.index)
    expected = intervals(run.delivery_day)
    if not stamps.equals(expected):
        msg = (
            f"the {model} forecast of {run.delivery_day} has {len(stamps)} intervals, not the "
            f"{len(expected)} quarter-hours of the day"
        )
        raise ExportError(msg)
    ordered = (values["p10"] <= values["p50"]) & (values["p50"] <= values["p90"])
    if not ordered.all():
        msg = (
            f"the {model} forecast of {run.delivery_day} does not have p10 <= p50 <= p90 everywhere"
        )
        raise ExportError(msg)
    return values[["p10", "p50", "p90"]]


def _live_year(
    model: str,
    days: Sequence[tuple[StoredRun, pd.DataFrame]],
    actual: pd.Series | None,
    now: datetime,
) -> Live:
    """Return the file of the forecasts of ``model`` for the runs of one delivery year.

    One value per quarter-hour from the start of the first day to the end of the last, null where
    no day is written. ``actual``, if given, is written for the live days only.
    """
    first, last = days[0][0].delivery_day, days[-1][0].delivery_day
    stamps = pd.date_range(
        day_bounds(first, MARKET_TZ)[0],
        day_bounds(last, MARKET_TZ)[1],
        freq=f"{_STEP_MINUTES}min",
        inclusive="left",
    ).tz_convert(UTC)
    values = pd.concat([frame for _, frame in days]).reindex(stamps)
    written: list[LiveDay] = []
    live_stamps = pd.DatetimeIndex([], tz=UTC)
    for run, frame in days:
        live = run.created_at < admie.gate_closure(run.delivery_day)
        if live:
            live_stamps = live_stamps.append(pd.DatetimeIndex(frame.index))
        written.append(
            {
                "day": run.delivery_day.isoformat(),
                "issued_at": _utc(run.issue_time),
                "made_at": _utc(run.created_at),
                "live": live,
                "fallback": run.fallback,
            }
        )
    document: Live = {
        "schema_version": _SCHEMA_VERSION,
        "generated_at": _utc(now),
        "model": model,
        "year": first.year,
        "start": _utc(stamps[0]),
        "step_minutes": _STEP_MINUTES,
        "days": written,
        "p10": _numbers(values["p10"]),
        "p50": _numbers(values["p50"]),
        "p90": _numbers(values["p90"]),
    }
    if actual is not None:
        document["actual"] = _numbers(actual.reindex(live_stamps).reindex(stamps))
    return document


def _live(
    conn: Connection, now: datetime, *, with_actuals: bool
) -> tuple[LiveIndex, dict[str, Live]]:
    """Return the index and the ``live-<model>-<year>`` files of every stored forecast."""
    stored: dict[str, list[StoredRun]] = {}
    for model in read_models(conn):
        if model in charts.PRICE_COPIES and not with_actuals:
            continue
        if not _MODEL_NAME.fullmatch(model):
            msg = f"no file can be named after the model {model!r}"
            raise ExportError(msg)
        kept: list[StoredRun] = []
        for run in read_runs(conn, model):
            live = run.created_at < admie.gate_closure(run.delivery_day)
            if run.fallback and not (with_actuals and live):
                logger.warning(
                    "%s of %s is left out of the forecasts: a fallback forecast repeats actual "
                    "prices",
                    run.delivery_day,
                    model,
                )
                continue
            kept.append(run)
        if kept:
            stored[model] = kept
    actual = None
    every = [run.delivery_day for runs in stored.values() for run in runs]
    if with_actuals and every:
        actual = actual_prices(Snapshot(conn, now), min(every), max(every) + timedelta(days=1))
    models: dict[str, LiveEntry] = {}
    documents: dict[str, Live] = {}
    for model, runs in stored.items():
        frame = read_model_forecasts(conn, model)
        years: dict[int, list[tuple[StoredRun, pd.DataFrame]]] = {}
        for run in runs:
            years.setdefault(run.delivery_day.year, []).append((run, _checked(frame, run, model)))
        for year, days in years.items():
            documents[f"live-{model}-{year}"] = _live_year(model, days, actual, now)
        models[model] = {
            "first_day": runs[0].delivery_day.isoformat(),
            "last_day": runs[-1].delivery_day.isoformat(),
            "years": sorted(years),
        }
    index: LiveIndex = {
        "schema_version": _SCHEMA_VERSION,
        "generated_at": _utc(now),
        "models": models,
    }
    return index, documents


def _scores(conn: Connection, now: datetime) -> Scores:
    """Return every stored score of every model, the earliest day first."""
    found = [(stored, model) for model in read_models(conn) for stored in read_scores(conn, model)]
    return {
        "schema_version": _SCHEMA_VERSION,
        "generated_at": _utc(now),
        "scores": [
            {
                "day": stored.delivery_day.isoformat(),
                "model": model,
                "mae": stored.score.mae,
                "rmae": stored.score.rmae,
                "pinball_loss": stored.score.pinball_loss,
                "coverage": stored.score.coverage,
                "fallback": stored.fallback,
            }
            for stored, model in sorted(found, key=lambda item: (item[0].delivery_day, item[1]))
        ],
    }


def _status(
    conn: Connection, runs: Sequence[StoredRun], recent: Sequence[StoredRun], now: datetime
) -> Status:
    retrieved = last_retrieved(conn)

    def source(name: str) -> Source:
        moment = retrieved.get(name)
        return {"last_ingest_at": None if moment is None else _utc(moment)}

    made = max((run.created_at for run in runs), default=None)
    return {
        "schema_version": _SCHEMA_VERSION,
        "generated_at": _utc(now),
        "sources": {
            "henex": source("henex"),
            "admie": source("admie"),
            "openmeteo": source("openmeteo"),
        },
        "last_forecast_at": None if made is None else _utc(made),
        "fallback_days": [run.delivery_day.isoformat() for run in recent if run.fallback],
    }


def _leaderboard(
    conn: Connection, runs: Sequence[RecordedRun], forecasts: pd.DataFrame, now: datetime
) -> Leaderboard:
    """Return the scores of the runs on the days that the pretrained weights cannot know."""
    forecasts = forecasts[pd.to_datetime(forecasts["day"]) >= UNSEEN_START]
    if forecasts.empty:
        msg = f"the runs have no common day from {UNSEEN_START:%Y-%m-%d} on"
        raise NoScoredDaysError(msg)
    actual = recorded_actuals(conn, runs, forecasts)
    days = sorted(date.fromisoformat(day) for day in daily_abs_errors(forecasts, actual).index)
    if not days:
        msg = "no common day of the runs has its actual prices"
        raise NoScoredDaysError(msg)
    table = score_table(forecasts, actual)
    columns = ["mae", "rmse", "rmae", "pinball", "coverage", "days"]
    numbers = table[columns].to_numpy(dtype=float).tolist()
    # R2 is on the intervals that every model is scored on, as MAE and RMSE are.
    errors = scored_errors(forecasts, actual)
    price = errors["ts_utc"].map(actual).to_numpy(dtype=float)
    total = float(((price - price.mean()) ** 2).sum())
    r2 = {
        model: None if total == 0 else 1 - float((errors[model] ** 2).sum()) / total
        for model in model_names(forecasts)
    }
    return {
        "schema_version": _SCHEMA_VERSION,
        "generated_at": _utc(now),
        "window": {
            "start": days[0].isoformat(),
            "end": (days[-1] + timedelta(days=1)).isoformat(),
            "scope": f"the {len(days)} days from {UNSEEN_START:%Y-%m-%d} that every run scored",
        },
        "rows": [
            {
                "model": str(model),
                "days": int(scored),
                "mae": mae,
                "rmse": rmse,
                "r2": r2[str(model)],
                "rmae": rmae,
                "pinball_loss": pinball,
                "coverage": coverage,
            }
            for model, (mae, rmse, rmae, pinball, coverage, scored) in zip(
                table.index, numbers, strict=True
            )
        ],
    }


def _check_days(name: str, days: Sequence[str]) -> None:
    """Raise unless ``days`` are in order and no day is twice."""
    if list(days) != sorted(set(days)):
        msg = f"{name}: the days are not in order, or one is there twice"
        raise ExportError(msg)


def _serialise(name: str, document: Mapping[str, object], schema_name: str | None = None) -> str:
    """Return ``document`` as JSON text after checking it against its schema.

    The schema is that of ``schema_name``, by default ``name``, the name of the file.
    """
    try:
        text = json.dumps(document, allow_nan=False, separators=(",", ":"))
        path = SCHEMAS_DIR / f"{schema_name or name}.schema.json"
        schema: object = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError) as exc:
        msg = f"{name}.json cannot be made: {exc}"
        raise ExportError(msg) from exc
    if not isinstance(schema, dict):
        msg = f"the schema of {name}.json is not an object"
        raise ExportError(msg)
    validator = Draft202012Validator(schema, format_checker=Draft202012Validator.FORMAT_CHECKER)
    error = next(iter(validator.iter_errors(json.loads(text))), None)
    if error is not None:
        msg = f"{name}.json does not fit its schema at {error.json_path}: {error.message[:300]}"
        raise ExportError(msg)
    return text + "\n"


def _stale(
    directory: Path,
    written: Mapping[str, str],
    months: Sequence[str],
    *,
    with_actuals: bool,
    all_models: bool,
) -> list[Path]:
    """Return the files of earlier runs in ``directory`` that must not stay.

    Month files that are not in ``months``. Without ``with_actuals``: every file with prices that
    this run does not replace. With ``all_models`` (the models of this run are known): every other
    model file. Model files without a year and ``forecasts.json`` are of an older layout and
    always go. The live files are all written every time, so any other one goes.
    """
    stale = [directory / "forecasts.json"]
    stale += [] if with_actuals else [directory / "market-daily.json"]
    stale += [p for p in sorted(directory.glob("live-*.json")) if p.stem not in written]
    wanted = {f"market-{month}" for month in months}
    stale += [
        path
        for path in sorted(directory.glob("market-*.json"))
        if charts.MONTH_FILE.fullmatch(path.stem) and path.stem not in wanted
    ]
    lost_prices = False
    for path in sorted(directory.glob("model-*.json")):
        if path.stem in written or path.stem == "model-errors":
            continue
        match = _MODEL_FILE.fullmatch(path.stem)
        priced = (
            match is not None
            and not with_actuals
            and (
                match["model"] in charts.PRICE_COPIES
                or '"actual":' in path.read_text("utf-8", "replace")
            )
        )
        lost_prices |= priced
        if match is None or all_models or priced:
            stale.append(path)
    # The index would list the files that go.
    if lost_prices and "models-index" not in written:
        stale.append(directory / "models-index.json")
    return stale


def _write(directory: Path, documents: Mapping[str, str]) -> None:
    """Write every document to a temporary file in ``directory``, then rename them all.

    Each rename is atomic (same file system), so a reader never sees half a file. The set is not:
    a reader between two renames, or after one that failed, sees an old and a new file.
    """
    temporary: list[tuple[Path, Path]] = []
    replaced: list[str] = []
    try:
        missing = [path for path in (directory, *directory.parents) if not path.exists()]
        directory.mkdir(parents=True, exist_ok=True)
        for path in missing:
            path.chmod(_DIRECTORY_MODE)
        for name, text in documents.items():
            with tempfile.NamedTemporaryFile(
                "w",
                encoding="utf-8",
                dir=directory,
                prefix=f".{name}.",
                suffix=".tmp",
                delete=False,
            ) as file:
                temporary.append((Path(file.name), directory / f"{name}.json"))
                file.write(text)
                file.flush()
                os.fsync(file.fileno())
            Path(file.name).chmod(_FILE_MODE)
        for source, target in temporary:
            source.replace(target)
            replaced.append(target.name)
    except OSError as exc:
        msg = f"cannot write to {directory} (replaced: {', '.join(replaced) or 'none'}): {exc}"
        raise ExportError(msg) from exc
    finally:
        for source, _ in temporary:
            source.unlink(missing_ok=True)


def _load_runs(
    leaderboard_runs: Sequence[Path], history_runs: Sequence[Path]
) -> tuple[list[RecordedRun], list[RecordedRun]]:
    """Read the run folders and refuse a model whose name no file can have."""
    if history_runs and not leaderboard_runs:
        msg = "history runs need the leaderboard runs, which decide the years they cover"
        raise ExportError(msg)
    recorded = [load_run(folder) for folder in leaderboard_runs]
    history = [load_run(folder) for folder in history_runs]
    unfit = {
        name
        for run in (*recorded, *history)
        for name in model_names(run.forecasts)
        if not _MODEL_NAME.fullmatch(name)
    }
    if unfit:
        msg = f"no file can be named after the model {', '.join(map(repr, sorted(unfit)))}"
        raise ExportError(msg)
    return recorded, history


def run_export(  # noqa: PLR0913 (one parameter per option of the command)
    conn: Connection,
    directory: Path,
    *,
    with_actuals: bool = False,
    leaderboard_runs: Sequence[Path] = (),
    history_runs: Sequence[Path] = (),
    all_months: bool = False,
) -> None:
    """Write the live forecasts, ``scores``, ``status`` and the market files to ``directory``.

    With ``leaderboard_runs``, the folders of recorded backtest runs, ``leaderboard.json``,
    ``model-errors.json``, ``models-index.json`` and one ``model-<name>-<year>.json`` per model
    and year too. ``history_runs`` are longer runs for the model files of the other years.
    Without them existing ones are left alone: they change only when a backtest does.
    ``market-daily.json`` is written only with ``with_actuals``; without it, files of an earlier
    run that hold prices are removed. A month file that cannot change any more is kept, unless
    ``all_months``. Every document is read in one transaction and checked before a file is removed
    or written.
    """
    if with_actuals:
        logger.warning(
            "the export includes actual HEnEx prices: publish it only if the terms of use allow it"
        )
    now = datetime.now(UTC)
    generated_at = _utc(now)
    recorded, history = _load_runs(leaderboard_runs, history_runs)
    merged = merge_runs(recorded) if recorded else None
    leaderboard = errors = index = None
    models: dict[str, charts.ModelForecasts] = {}
    with consistent_read(conn):
        runs = read_runs(conn, SITE_MODEL)
        live_index, live = _live(conn, now, with_actuals=with_actuals)
        scores = _scores(conn, now)
        status = _status(conn, runs, runs[-STATUS_DAYS:], now)
        recent_market = charts.market_recent(conn, now, generated_at, with_actuals=with_actuals)
        daily_market = charts.market_daily(conn, now, generated_at) if with_actuals else None
        plants = charts.plants(conn, now, generated_at)
        months, month_documents = charts.market_months(
            conn,
            directory,
            now,
            generated_at,
            with_actuals=with_actuals,
            all_months=all_months,
        )
        if merged is not None:
            leaderboard = _leaderboard(conn, recorded, merged, now)
            errors = charts.model_errors(conn, recorded, merged, generated_at)
            index, models = charts.model_files(
                conn, recorded, history, generated_at, with_actuals=with_actuals
            )
    for name, document in live.items():
        _check_days(f"{name}.json", [day["day"] for day in document["days"]])
    for model in {score["model"] for score in scores["scores"]}:
        _check_days("scores.json", [s["day"] for s in scores["scores"] if s["model"] == model])
    _check_days("status.json", status["fallback_days"])
    documents = {
        "live-index": _serialise("live-index", live_index),
        "scores": _serialise("scores", scores),
        "status": _serialise("status", status),
    }
    for name, document in live.items():
        documents[name] = _serialise(name, document, "live")
    documents["market-recent"] = _serialise("market-recent", recent_market)
    documents["plants"] = _serialise("plants", plants)
    if daily_market is not None:
        documents["market-daily"] = _serialise("market-daily", daily_market)
    if leaderboard is not None and errors is not None:
        documents["leaderboard"] = _serialise("leaderboard", leaderboard)
        documents["model-errors"] = _serialise("model-errors", errors)
    documents["market-months"] = _serialise("market-months", months)
    for name, month in month_documents.items():
        documents[name] = _serialise(name, month, "market-recent")
    if index is not None:
        documents["models-index"] = _serialise("models-index", index)
    for name, model in models.items():
        documents[name] = _serialise(name, model, "model")
    try:
        for path in _stale(
            directory,
            documents,
            months["months"],
            with_actuals=with_actuals,
            all_models=merged is not None,
        ):
            path.unlink(missing_ok=True)
    except OSError as exc:
        msg = f"cannot remove an old file in {directory}: {exc}"
        raise ExportError(msg) from exc
    _write(directory, documents)
    logger.info(
        "exported %d forecast days of %d models and %d scores to %s",
        sum(len(document["days"]) for document in live.values()),
        len(live_index["models"]),
        len(scores["scores"]),
        directory,
    )
