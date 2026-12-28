"""Daily forecasts and their scores.

The tables are created by the migrations in ``db/migrations``. A forecast is derived output, not
raw data: a rerun of the same model and delivery day replaces its rows, its score included. Two
exceptions keep the live record: a run made before the gate closure of its day is never replaced
by one made after, nor, unless it is a fallback itself, by a fallback.
"""

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime

import pandas as pd
import psycopg
from psycopg.rows import TupleRow
from psycopg.types.json import Jsonb

from epp.errors import EppError, StoreError
from epp.ingest import admie
from epp.store.observations import Connection

# Held until the end of the transaction, so reruns of one model and day run one after the other.
_LOCK = "SELECT pg_advisory_xact_lock(%s)"

# clock_timestamp(), not now(): now() is when the transaction started, before a wait for the lock.
_SELECT_EXISTING = """
SELECT clock_timestamp(), created_at, fallback
FROM (SELECT 1) AS one
LEFT JOIN forecast_run ON model = %s AND delivery_day = %s
"""

_DELETE_RUN = "DELETE FROM forecast_run WHERE model = %s AND delivery_day = %s"

_INSERT_RUN = """
INSERT INTO forecast_run
    (model, delivery_day, issue_time, data_cutoff, fallback, git_sha, git_dirty, lock_sha256,
     config, created_at)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
RETURNING id
"""

_INSERT_FORECAST = """
INSERT INTO forecast (run_id, ts_utc, p10, p50, p90) VALUES (%s, %s, %s, %s, %s)
"""

_SELECT_FORECASTS = """
SELECT r.id, r.model, r.created_at, f.ts_utc, f.p10, f.p50, f.p90
FROM forecast_run r
JOIN forecast f ON f.run_id = r.id
WHERE r.delivery_day = %s
ORDER BY r.id, f.ts_utc
"""

_SELECT_MODELS = "SELECT DISTINCT model FROM forecast_run ORDER BY model"

_SELECT_MODEL_FORECASTS = """
SELECT r.id, f.ts_utc, f.p10, f.p50, f.p90
FROM forecast_run r
JOIN forecast f ON f.run_id = r.id
WHERE r.model = %s
ORDER BY f.ts_utc
"""

_SELECT_RUNS = """
SELECT id, delivery_day, issue_time, created_at, fallback
FROM forecast_run WHERE model = %s ORDER BY delivery_day
"""

_SELECT_SCORES = """
SELECT r.delivery_day, r.fallback, s.mae, s.naive_mae, s.rmae, s.pinball_loss, s.coverage
FROM forecast_score s
JOIN forecast_run r ON r.id = s.run_id
WHERE r.model = %s
ORDER BY r.delivery_day
"""

_UPSERT_SCORE = """
INSERT INTO forecast_score (run_id, mae, naive_mae, rmae, pinball_loss, coverage)
VALUES (%s, %s, %s, %s, %s, %s)
ON CONFLICT (run_id) DO UPDATE SET
    scored_at = now(),
    mae = EXCLUDED.mae,
    naive_mae = EXCLUDED.naive_mae,
    rmae = EXCLUDED.rmae,
    pinball_loss = EXCLUDED.pinball_loss,
    coverage = EXCLUDED.coverage
"""


class LiveForecastError(EppError):
    """The stored forecast is live and the new one may not replace it."""


@dataclass(frozen=True)
class ForecastRun:
    """What is stored of the forecast of one model for one delivery day."""

    model: str
    delivery_day: date
    issue_time: datetime
    data_cutoff: datetime
    fallback: bool
    git_sha: str
    git_dirty: bool
    lock_sha256: str
    config: Mapping[str, object]


@dataclass(frozen=True)
class Score:
    """The score of one forecast run. ``rmae`` is None when ``naive_mae`` is 0."""

    mae: float
    naive_mae: float
    rmae: float | None
    pinball_loss: float
    coverage: float


@dataclass(frozen=True)
class StoredRun:
    """A stored forecast run, without its values."""

    run_id: int
    delivery_day: date
    issue_time: datetime
    created_at: datetime
    fallback: bool


@dataclass(frozen=True)
class StoredScore:
    """The score of the run of one delivery day."""

    delivery_day: date
    fallback: bool
    score: Score


def _lock_key(model: str, day: date) -> int:
    """Return the advisory lock key of the forecasts of ``model`` for ``day`` (a signed bigint)."""
    digest = hashlib.sha256(f"forecast_run/{model}/{day.isoformat()}".encode()).digest()
    return int.from_bytes(digest[:8], signed=True)


def _check_replaceable(cursor: psycopg.Cursor[TupleRow], run: ForecastRun) -> datetime:
    """Return the creation time of ``run``, or raise if it may not replace the stored run.

    A forecast is live if it was made before the gate closure of its delivery day: no price can
    exist before it. A live forecast is never replaced by one that is not, and a live forecast of
    a model never by a fallback.
    """
    cursor.execute(_SELECT_EXISTING, (run.model, run.delivery_day))
    now, made, fallback = cursor.fetchone() or (None, None, None)
    if not isinstance(now, datetime):
        msg = "replace_forecast: the database returned no time"
        raise StoreError(msg)
    closure = admie.gate_closure(run.delivery_day)
    if isinstance(made, datetime) and made < closure <= now:
        msg = (
            f"the {run.model} forecast of {run.delivery_day} made at {made.isoformat()} is kept: "
            f"it was made before the gate closure ({closure.isoformat()}), unlike a new one"
        )
        raise LiveForecastError(msg)
    if isinstance(made, datetime) and made < closure and not fallback and run.fallback:
        msg = (
            f"the {run.model} forecast of {run.delivery_day} made at {made.isoformat()} is kept: "
            "it is live and not a fallback, unlike the new one"
        )
        raise LiveForecastError(msg)
    return now


def replace_forecast(conn: Connection, run: ForecastRun, values: pd.DataFrame) -> int:
    """Replace the forecast of the model and day of ``run`` in one transaction. Returns the run id.

    ``values`` has the columns ``ts_utc``, ``p10``, ``p50`` and ``p90``. Raises
    ``LiveForecastError`` when the stored run must be kept (``_check_replaceable``).
    """
    try:
        with conn.transaction(), conn.cursor() as cursor:
            cursor.execute(_LOCK, (_lock_key(run.model, run.delivery_day),))
            created_at = _check_replaceable(cursor, run)
            cursor.execute(_DELETE_RUN, (run.model, run.delivery_day))
            cursor.execute(
                _INSERT_RUN,
                (
                    run.model,
                    run.delivery_day,
                    run.issue_time,
                    run.data_cutoff,
                    run.fallback,
                    run.git_sha,
                    run.git_dirty,
                    run.lock_sha256,
                    Jsonb(dict(run.config)),
                    created_at,
                ),
            )
            row = cursor.fetchone()
            if row is None:
                msg = "replace_forecast: the database returned no run id"
                raise StoreError(msg)
            run_id = int(row[0])
            quantiles = values[["p10", "p50", "p90"]].to_numpy(dtype=float).tolist()
            cursor.executemany(
                _INSERT_FORECAST,
                [(run_id, ts, *row) for ts, row in zip(values["ts_utc"], quantiles, strict=True)],
            )
    except psycopg.Error as exc:
        msg = f"replace_forecast failed: {type(exc).__name__}: {exc}"
        raise StoreError(msg) from exc
    return run_id


def replace_forecasts(
    conn: Connection, forecasts: Sequence[tuple[ForecastRun, pd.DataFrame]]
) -> dict[str, int | LiveForecastError]:
    """``replace_forecast`` several models of one day in one transaction.

    Returns the run id of each model, or why its stored run was kept: that does not stop the
    others. Any other error stores nothing.
    """
    stored: dict[str, int | LiveForecastError] = {}
    try:
        with conn.transaction():
            # By name, so that two runs at once take the locks in the same order.
            for run, values in sorted(forecasts, key=lambda item: item[0].model):
                try:
                    stored[run.model] = replace_forecast(conn, run, values)
                except LiveForecastError as exc:
                    stored[run.model] = exc
    except psycopg.Error as exc:
        msg = f"replace_forecasts failed: {type(exc).__name__}: {exc}"
        raise StoreError(msg) from exc
    return stored


def read_forecasts(conn: Connection, day: date) -> pd.DataFrame:
    """Return the forecasts of every run of the delivery day ``day``.

    Columns: ``run_id``, ``model``, ``created_at``, ``ts_utc``, ``p10``, ``p50`` and ``p90``.
    """
    try:
        with conn.cursor() as cursor:
            cursor.execute(_SELECT_FORECASTS, (day,))
            frame = pd.DataFrame(
                cursor.fetchall(),
                columns=["run_id", "model", "created_at", "ts_utc", "p10", "p50", "p90"],
            )
    except psycopg.Error as exc:
        msg = f"read_forecasts failed for {day}: {type(exc).__name__}: {exc}"
        raise StoreError(msg) from exc
    for column in ("created_at", "ts_utc"):
        frame[column] = pd.to_datetime(frame[column], utc=True)
    return frame


def read_models(conn: Connection) -> list[str]:
    """Return the models that have a stored forecast run, in order of name."""
    try:
        with conn.cursor() as cursor:
            cursor.execute(_SELECT_MODELS)
            return [str(row[0]) for row in cursor.fetchall()]
    except psycopg.Error as exc:
        msg = f"read_models failed: {type(exc).__name__}: {exc}"
        raise StoreError(msg) from exc


def read_model_forecasts(conn: Connection, model: str) -> pd.DataFrame:
    """Return every stored forecast value of ``model``, the earliest quarter-hour first.

    Columns: ``run_id``, ``ts_utc``, ``p10``, ``p50`` and ``p90``.
    """
    try:
        with conn.cursor() as cursor:
            cursor.execute(_SELECT_MODEL_FORECASTS, (model,))
            frame = pd.DataFrame(
                cursor.fetchall(), columns=["run_id", "ts_utc", "p10", "p50", "p90"]
            )
    except psycopg.Error as exc:
        msg = f"read_model_forecasts failed for {model}: {type(exc).__name__}: {exc}"
        raise StoreError(msg) from exc
    frame["ts_utc"] = pd.to_datetime(frame["ts_utc"], utc=True)
    return frame


def read_runs(conn: Connection, model: str) -> list[StoredRun]:
    """Return the stored runs of ``model``, the earliest delivery day first."""
    try:
        with conn.cursor() as cursor:
            cursor.execute(_SELECT_RUNS, (model,))
            return [StoredRun(*row) for row in cursor.fetchall()]
    except psycopg.Error as exc:
        msg = f"read_runs failed for {model}: {type(exc).__name__}: {exc}"
        raise StoreError(msg) from exc


def read_scores(conn: Connection, model: str) -> list[StoredScore]:
    """Return the stored scores of ``model``, the earliest delivery day first."""
    try:
        with conn.cursor() as cursor:
            cursor.execute(_SELECT_SCORES, (model,))
            return [StoredScore(row[0], row[1], Score(*row[2:])) for row in cursor.fetchall()]
    except psycopg.Error as exc:
        msg = f"read_scores failed for {model}: {type(exc).__name__}: {exc}"
        raise StoreError(msg) from exc


def upsert_scores(conn: Connection, scores: Mapping[int, Score]) -> None:
    """Insert or replace the score of each run id, in one transaction."""
    try:
        with conn.transaction(), conn.cursor() as cursor:
            for run_id, score in scores.items():
                cursor.execute(
                    _UPSERT_SCORE,
                    (
                        run_id,
                        score.mae,
                        score.naive_mae,
                        score.rmae,
                        score.pinball_loss,
                        score.coverage,
                    ),
                )
    except psycopg.Error as exc:
        msg = f"upsert_scores failed: {type(exc).__name__}: {exc}"
        raise StoreError(msg) from exc
