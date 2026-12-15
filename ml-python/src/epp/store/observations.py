"""Append-only, bitemporal observations.

``observation`` rows are only ever inserted, never updated or deleted. Every published file or
model run is its own vintage with its own ``available_at``. Re-ingesting data that is already
stored inserts nothing. The tables are created by the migrations in ``db/migrations``.
"""

import logging
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

import pandas as pd
import psycopg

from epp.errors import StoreError
from epp.ingest.availability import available_at
from epp.timegrid import MARKET_TZ, Point, day_bounds, issue_time, require_aware

logger = logging.getLogger(__name__)

Connection = psycopg.Connection[tuple[Any, ...]]

_INSERT_ISSUED = """
INSERT INTO observation
    (series_id, ts_utc, available_at, value, resolution_minutes, issued_at, retrieved_at)
VALUES (%s, %s, %s, %s, %s, %s, %s)
ON CONFLICT DO NOTHING
"""

_SELECT_AS_OF = """
SELECT DISTINCT ON (series_id, ts_utc)
       series_id, ts_utc, available_at, value, resolution_minutes, issued_at, retrieved_at
FROM observation
WHERE series_id = ANY(%(series_ids)s)
  AND ts_utc >= %(start)s AND ts_utc < %(end)s
  AND available_at <= %(as_of)s
ORDER BY series_id, ts_utc, available_at DESC
"""

_SELECT_KNOWN_AT_ISSUE = """
SELECT DISTINCT ON (w.day, o.series_id, o.ts_utc)
       w.day, o.series_id, o.ts_utc, o.value, o.resolution_minutes, o.available_at
FROM unnest(%s::date[], %s::timestamptz[], %s::timestamptz[], %s::timestamptz[])
     AS w (day, window_start, window_end, issued)
JOIN observation o
  ON o.series_id = ANY(%s)
 AND o.ts_utc >= w.window_start AND o.ts_utc < w.window_end
 AND o.available_at <= w.issued
ORDER BY w.day, o.series_id, o.ts_utc, o.available_at DESC
"""
_KNOWN_COLUMNS = ["day", "series_id", "ts_utc", "value", "resolution_minutes", "available_at"]

_SELECT_VERSIONS = """
SELECT DISTINCT (ts_utc AT TIME ZONE %s)::date, issued_at
FROM observation
WHERE series_id = %s
"""

_SELECT_RUNS = """
SELECT issued_at
FROM observation
WHERE series_id = ANY(%s)
GROUP BY issued_at
HAVING count(DISTINCT series_id) = %s
"""


@dataclass(frozen=True)
class Observation:
    """One stored vintage of one value."""

    series_id: str
    ts_utc: datetime
    available_at: datetime
    value: float
    resolution_minutes: int
    issued_at: datetime
    retrieved_at: datetime


@contextmanager
def _store_errors(operation: str, series: str) -> Iterator[None]:
    """Turn a ``psycopg.Error`` into a ``StoreError`` naming the operation and series."""
    try:
        yield
    except psycopg.Error as exc:
        msg = f"{operation} failed for {series}: {type(exc).__name__}: {exc}"
        raise StoreError(msg) from exc


def write_issued(
    conn: Connection,
    series_id: str,
    points: Sequence[Point],
    issued_at: datetime,
    retrieved_at: datetime,
) -> int:
    """Insert the points of one vintage (a file or model run). Returns the rows inserted.

    A vintage already stored is skipped by the primary key, so re-ingesting it inserts nothing.
    """
    require_aware(issued_at=issued_at, retrieved_at=retrieved_at)
    available = available_at(series_id, issued_at)
    rows = [
        (series_id, p.ts_utc, available, p.value, p.resolution_minutes, issued_at, retrieved_at)
        for p in points
    ]
    with _store_errors("write_issued", series_id), conn.transaction(), conn.cursor() as cursor:
        cursor.executemany(_INSERT_ISSUED, rows)
        inserted = max(cursor.rowcount, 0)
    logger.info(
        "%s: %d points, %d rows inserted",
        series_id,
        len(points),
        inserted,
        extra={"series": series_id, "points": len(points), "inserted": inserted},
    )
    return inserted


def read_as_of(
    conn: Connection,
    series_ids: Sequence[str],
    start: datetime,
    end: datetime,
    as_of: datetime,
) -> list[Observation]:
    """Return the latest vintage known at ``as_of`` per series and timestamp in ``[start, end)``."""
    require_aware(start=start, end=end, as_of=as_of)
    with _store_errors("read_as_of", ", ".join(series_ids)), conn.cursor() as cursor:
        cursor.execute(
            _SELECT_AS_OF,
            {"series_ids": list(series_ids), "start": start, "end": end, "as_of": as_of},
        )
        return [Observation(*row) for row in cursor.fetchall()]


def read_known_at_issue(
    conn: Connection, series_ids: Sequence[str], days: Sequence[date], *, days_back: int = 0
) -> pd.DataFrame:
    """Return, for each delivery day of ``days``, the values known when its forecast is issued.

    The values cover the delivery days from ``day - days_back`` to ``day``. Each is the latest
    vintage with ``available_at <= issue_time(day)``. This is the only way features and models
    read their inputs, so nothing published later can reach them. ``day`` is the day the forecast
    is for, not the day of ``ts_utc``, so with ``days_back`` a value appears once per day using it.
    """
    starts = [day_bounds(day - timedelta(days=days_back), MARKET_TZ)[0] for day in days]
    ends = [day_bounds(day, MARKET_TZ)[1] for day in days]
    issued = [issue_time(day) for day in days]
    with _store_errors("read_known_at_issue", ", ".join(series_ids)), conn.cursor() as cursor:
        cursor.execute(_SELECT_KNOWN_AT_ISSUE, (list(days), starts, ends, issued, list(series_ids)))
        frame = pd.DataFrame(cursor.fetchall(), columns=_KNOWN_COLUMNS)
    for column in ("ts_utc", "available_at"):
        frame[column] = pd.to_datetime(frame[column], utc=True)
    return frame


def stored_versions(conn: Connection, series_id: str) -> set[tuple[date, datetime]]:
    """Return the delivery day and ``issued_at`` of every stored file of ``series_id``.

    Both are needed: a source can publish the files of several days in the same minute.
    """
    with _store_errors("stored_versions", series_id), conn.cursor() as cursor:
        cursor.execute(_SELECT_VERSIONS, (MARKET_TZ.key, series_id))
        return {(row[0], row[1]) for row in cursor.fetchall()}


def stored_runs(conn: Connection, series_ids: Sequence[str]) -> set[datetime]:
    """Return the ``issued_at`` of the model runs stored for every one of ``series_ids``."""
    with _store_errors("stored_runs", ", ".join(series_ids)), conn.cursor() as cursor:
        cursor.execute(_SELECT_RUNS, (list(series_ids), len(series_ids)))
        return {row[0] for row in cursor.fetchall()}
