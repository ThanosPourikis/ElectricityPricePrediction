"""Write the JSON files of the website from the database.

The contract is the JSON schemas in ``schemas/``. Actual prices are left out unless asked for
(HEnEx terms). That includes fallback forecasts, whose P50 is the EPF naive forecast: a copy of
the prices of an earlier day. Even when asked for, they are written for live days only: next to a
forecast made afterwards they would be a look at the holdout (DEC-021), as ``score`` refuses it.
A fallback day that is not live is left out for the same reason.
"""

import json
import logging
import os
import tempfile
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import NotRequired, TypedDict

import pandas as pd
from jsonschema import Draft202012Validator

from epp.backtest.leaderboard import (
    RecordedRun,
    load_run,
    merge_runs,
    recorded_actuals,
    score_table,
)
from epp.backtest.metrics import UNSEEN_START, daily_abs_errors
from epp.backtest.run import NoScoredDaysError, actual_prices
from epp.errors import EppError
from epp.ingest import admie
from epp.slots import intervals
from epp.store.db import consistent_read
from epp.store.forecasts import (
    StoredRun,
    read_forecasts,
    read_runs,
    read_scores,
)
from epp.store.observations import Connection, Snapshot, last_retrieved

logger = logging.getLogger(__name__)

# The model the website shows, provisional until Phase 4 ends.
SITE_MODEL = "average_full"
# The delivery days with a forecast that the site shows.
RECENT_DAYS = 14
SCHEMAS_DIR = Path(__file__).resolve().parents[4] / "schemas"
_SCHEMA_VERSION = 1
# Readable by the web server, which runs as another user.
_FILE_MODE = 0o644
_DIRECTORY_MODE = 0o755


class ExportError(EppError):
    """A document is wrong, or cannot be written (the message names the replaced files)."""


class Point(TypedDict):
    ts: str
    p10: float
    p50: float
    p90: float
    actual: NotRequired[float]


class Day(TypedDict):
    day: str
    issued_at: str
    made_at: str
    live: bool
    fallback: bool
    points: list[Point]


class Forecasts(TypedDict):
    schema_version: int
    generated_at: str
    model: str
    days: list[Day]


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


def _points(conn: Connection, run: StoredRun, actual: pd.Series | None) -> list[Point]:
    """Return the checked points of ``run``, with the actual prices of ``actual`` if given."""
    frame = read_forecasts(conn, run.delivery_day)
    frame = frame[frame["run_id"] == run.run_id]
    stamps = pd.DatetimeIndex(frame["ts_utc"])
    expected = intervals(run.delivery_day)
    if not stamps.equals(expected):
        msg = (
            f"the forecast of {run.delivery_day} has {len(stamps)} intervals, not the "
            f"{len(expected)} quarter-hours of the day"
        )
        raise ExportError(msg)
    ordered = (frame["p10"] <= frame["p50"]) & (frame["p50"] <= frame["p90"])
    if not ordered.all():
        msg = f"the forecast of {run.delivery_day} does not have p10 <= p50 <= p90 everywhere"
        raise ExportError(msg)
    points: list[Point] = []
    for ts, p10, p50, p90 in zip(stamps, frame["p10"], frame["p50"], frame["p90"], strict=True):
        point: Point = {"ts": _utc(ts), "p10": float(p10), "p50": float(p50), "p90": float(p90)}
        if actual is not None and ts in actual.index:
            point["actual"] = float(actual[ts])
        points.append(point)
    return points


def _forecasts(
    conn: Connection, runs: Sequence[StoredRun], now: datetime, *, with_actuals: bool
) -> Forecasts:
    actual = None
    if with_actuals and runs:
        first, last = runs[0].delivery_day, runs[-1].delivery_day
        actual = actual_prices(Snapshot(conn, now), first, last + timedelta(days=1))
    days: list[Day] = []
    for run in runs:
        live = run.created_at < admie.gate_closure(run.delivery_day)
        if run.fallback and not (with_actuals and live):
            logger.warning(
                "%s is left out of the forecasts: a fallback forecast repeats actual prices",
                run.delivery_day,
            )
            continue
        days.append(
            {
                "day": run.delivery_day.isoformat(),
                "issued_at": _utc(run.issue_time),
                "made_at": _utc(run.created_at),
                "live": live,
                "fallback": run.fallback,
                "points": _points(conn, run, actual if live else None),
            }
        )
    return {
        "schema_version": _SCHEMA_VERSION,
        "generated_at": _utc(now),
        "model": SITE_MODEL,
        "days": days,
    }


def _scores(conn: Connection, now: datetime) -> Scores:
    return {
        "schema_version": _SCHEMA_VERSION,
        "generated_at": _utc(now),
        "scores": [
            {
                "day": stored.delivery_day.isoformat(),
                "model": SITE_MODEL,
                "mae": stored.score.mae,
                "rmae": stored.score.rmae,
                "pinball_loss": stored.score.pinball_loss,
                "coverage": stored.score.coverage,
                "fallback": stored.fallback,
            }
            for stored in read_scores(conn, SITE_MODEL)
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


def _leaderboard(conn: Connection, runs: Sequence[RecordedRun], now: datetime) -> Leaderboard:
    """Return the scores of the runs on the days that the pretrained weights cannot know."""
    forecasts = merge_runs(runs)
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
    numbers = table[["mae", "rmae", "pinball", "coverage", "days"]].to_numpy(dtype=float).tolist()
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
                "rmae": rmae,
                "pinball_loss": pinball,
                "coverage": coverage,
            }
            for model, (mae, rmae, pinball, coverage, scored) in zip(
                table.index, numbers, strict=True
            )
        ],
    }


def _check_days(name: str, days: Sequence[str]) -> None:
    """Raise unless ``days`` are in order and no day is twice."""
    if list(days) != sorted(set(days)):
        msg = f"{name}: the days are not in order, or one is there twice"
        raise ExportError(msg)


def _serialise(name: str, document: Mapping[str, object]) -> str:
    """Return ``document`` as JSON text after checking it against the schema of ``name``."""
    try:
        text = json.dumps(document, allow_nan=False, separators=(",", ":"))
        schema: object = json.loads((SCHEMAS_DIR / f"{name}.schema.json").read_text("utf-8"))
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


def run_export(
    conn: Connection,
    directory: Path,
    *,
    with_actuals: bool = False,
    leaderboard_runs: Sequence[Path] = (),
) -> None:
    """Write ``forecasts.json``, ``scores.json`` and ``status.json`` to ``directory``.

    With ``leaderboard_runs``, the folders of recorded backtest runs, ``leaderboard.json`` too.
    Without them an existing one is left alone: it changes only when a backtest does.
    Every document is read in one transaction and checked before the first file is written.
    """
    if with_actuals:
        logger.warning(
            "the export includes actual HEnEx prices: publish it only if the terms of use allow it"
        )
    now = datetime.now(UTC)
    recorded = [load_run(folder) for folder in leaderboard_runs]
    with consistent_read(conn):
        runs = read_runs(conn, SITE_MODEL)
        recent = runs[-RECENT_DAYS:]
        forecasts = _forecasts(conn, recent, now, with_actuals=with_actuals)
        scores = _scores(conn, now)
        status = _status(conn, runs, recent, now)
        leaderboard = _leaderboard(conn, recorded, now) if recorded else None
    _check_days("forecasts.json", [day["day"] for day in forecasts["days"]])
    _check_days("scores.json", [score["day"] for score in scores["scores"]])
    _check_days("status.json", status["fallback_days"])
    documents = {
        "forecasts": _serialise("forecasts", forecasts),
        "scores": _serialise("scores", scores),
        "status": _serialise("status", status),
    }
    if leaderboard is not None:
        documents["leaderboard"] = _serialise("leaderboard", leaderboard)
    _write(directory, documents)
    logger.info(
        "exported %d forecast days and %d scores of %s to %s",
        len(forecasts["days"]),
        len(scores["scores"]),
        SITE_MODEL,
        directory,
    )
