"""Backtest runs: one ``backtest_run`` row with its scores and model configs, never updated.

The tables are created by the migrations in ``db/migrations``. ``insert_run`` does not commit: the
caller runs it inside a transaction, so the rows of a run whose report could not be written are
rolled back.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

import pandas as pd
import psycopg
from psycopg.types.json import Jsonb

from epp.errors import StoreError
from epp.store.observations import Connection

_INSERT_RUN = """
INSERT INTO backtest_run
    (git_sha, git_dirty, lock_sha256, data_cutoff, data_sha256, window_start, window_end,
     duration_seconds, peak_memory_mb, folder)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
RETURNING id
"""

_INSERT_SCORE = """
INSERT INTO backtest_score
    (run_id, model, scope, days, mae, rmse, rmae, pinball_loss, coverage)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
"""

_INSERT_MODEL = "INSERT INTO backtest_model (run_id, model, config) VALUES (%s, %s, %s)"


@dataclass(frozen=True)
class RunRecord:
    """What is stored of a run itself."""

    git_sha: str
    git_dirty: bool
    lock_sha256: str
    data_cutoff: datetime
    data_sha256: str
    window_start: date
    window_end: date
    duration_seconds: float
    peak_memory_mb: float
    folder: str


def insert_run(
    conn: Connection,
    record: RunRecord,
    scores: pd.DataFrame,
    intervals: pd.DataFrame,
    configs: Mapping[str, Mapping[str, Any]],
) -> int:
    """Insert a run, its scores and its model configs. Returns the run id.

    ``scores`` has the columns of ``epp.backtest.metrics.scores`` and ``intervals`` those of
    ``interval_scores``. A score with no interval score for its scope gets NULL for the pinball
    loss and the coverage.
    """
    interval_of: dict[tuple[str, str], tuple[float | None, float | None]] = {
        (row["scope"], row["model"]): (float(row["pinball"]), float(row["coverage"]))
        for row in intervals.to_dict("records")
    }
    try:
        with conn.cursor() as cursor:
            cursor.execute(
                _INSERT_RUN,
                (
                    record.git_sha,
                    record.git_dirty,
                    record.lock_sha256,
                    record.data_cutoff,
                    record.data_sha256,
                    record.window_start,
                    record.window_end,
                    record.duration_seconds,
                    record.peak_memory_mb,
                    record.folder,
                ),
            )
            row = cursor.fetchone()
            if row is None:
                msg = "insert_run: the database returned no run id"
                raise StoreError(msg)
            run_id = int(row[0])
            for score in scores.to_dict("records"):
                pinball, coverage = interval_of.get((score["scope"], score["model"]), (None, None))
                cursor.execute(
                    _INSERT_SCORE,
                    (
                        run_id,
                        score["model"],
                        score["scope"],
                        int(score["days"]),
                        float(score["mae"]),
                        float(score["rmse"]),
                        float(score["rmae"]),
                        pinball,
                        coverage,
                    ),
                )
            for model, config in configs.items():
                cursor.execute(_INSERT_MODEL, (run_id, model, Jsonb(dict(config))))
    except psycopg.Error as exc:
        msg = f"insert_run failed: {type(exc).__name__}: {exc}"
        raise StoreError(msg) from exc
    return run_id
