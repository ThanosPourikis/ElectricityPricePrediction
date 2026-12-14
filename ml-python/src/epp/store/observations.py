"""Append-only, bitemporal observations.

``observation`` rows are only ever inserted, never updated or deleted. A revised value is a
new row with a later ``available_at``. Re-ingesting data that is already stored inserts
nothing. The tables are created by the migrations in ``db/migrations``.
"""

import logging
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import psycopg

from epp.errors import StoreError
from epp.ingest.availability import available_at
from epp.timegrid import Point

logger = logging.getLogger(__name__)

Connection = psycopg.Connection[tuple[Any, ...]]

_CREATE_INCOMING = """
CREATE TEMP TABLE incoming (
    ts_utc             timestamptz      NOT NULL,
    available_at       timestamptz      NOT NULL,
    value              double precision NOT NULL,
    resolution_minutes smallint         NOT NULL
)
"""

_DROP_INCOMING = "DROP TABLE incoming"

_COPY_INCOMING = "COPY incoming (ts_utc, available_at, value, resolution_minutes) FROM STDIN"

_INSERT_ISSUED = """
INSERT INTO observation
    (series_id, ts_utc, available_at, value, resolution_minutes, issued_at, retrieved_at)
SELECT %(series_id)s, ts_utc, available_at, value, resolution_minutes, %(issued_at)s,
       %(retrieved_at)s
FROM incoming
ON CONFLICT DO NOTHING
"""

_INSERT_REVISABLE = """
WITH latest AS (
    SELECT DISTINCT ON (ts_utc) ts_utc, value, resolution_minutes
    FROM observation
    WHERE series_id = %(series_id)s AND ts_utc IN (SELECT ts_utc FROM incoming)
    ORDER BY ts_utc, available_at DESC
),
classified AS (
    SELECT i.ts_utc, i.available_at, i.value, i.resolution_minutes,
           l.ts_utc IS NULL AS is_new,
           l.ts_utc IS NOT NULL AND (
               l.value IS DISTINCT FROM i.value
               OR l.resolution_minutes IS DISTINCT FROM i.resolution_minutes
           ) AS is_revised
    FROM incoming i
    LEFT JOIN latest l ON l.ts_utc = i.ts_utc
),
inserted AS (
    INSERT INTO observation
        (series_id, ts_utc, available_at, value, resolution_minutes, issued_at, retrieved_at)
    SELECT %(series_id)s, ts_utc,
           CASE WHEN is_new THEN available_at
                ELSE greatest(%(retrieved_at)s::timestamptz, available_at) END,
           value, resolution_minutes, NULL, %(retrieved_at)s
    FROM classified
    WHERE is_new OR is_revised
    ON CONFLICT DO NOTHING
    RETURNING 1
)
SELECT (SELECT count(*) FROM classified WHERE is_new),
       (SELECT count(*) FROM classified WHERE is_revised),
       (SELECT count(*) FROM classified WHERE NOT is_new AND NOT is_revised),
       (SELECT count(*) FROM inserted)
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


@dataclass(frozen=True)
class Observation:
    """One stored vintage of one value."""

    series_id: str
    ts_utc: datetime
    available_at: datetime
    value: float
    resolution_minutes: int
    issued_at: datetime | None
    retrieved_at: datetime


@dataclass(frozen=True)
class WriteSummary:
    """What ``write_revisable`` did, per point."""

    new: int
    revised: int
    unchanged: int
    skipped_by_conflict: int

    @property
    def inserted(self) -> int:
        """Rows actually inserted."""
        return self.new + self.revised - self.skipped_by_conflict


@contextmanager
def _store_errors(operation: str, series: str) -> Iterator[None]:
    """Turn a ``psycopg.Error`` into a ``StoreError`` naming the operation and series."""
    try:
        yield
    except psycopg.Error as exc:
        msg = f"{operation} failed for {series}: {type(exc).__name__}: {exc}"
        raise StoreError(msg) from exc


def _require_aware(**moments: datetime) -> None:
    for name, moment in moments.items():
        if moment.tzinfo is None:
            msg = f"{name} must be timezone-aware"
            raise ValueError(msg)


def _copy_incoming(
    cursor: psycopg.Cursor[tuple[Any, ...]],
    series_id: str,
    points: Sequence[Point],
    issued_at: datetime | None,
) -> None:
    cursor.execute(_CREATE_INCOMING)
    with cursor.copy(_COPY_INCOMING) as copy:
        for point in points:
            copy.write_row(
                (
                    point.ts_utc,
                    available_at(series_id, point.ts_utc, issued_at),
                    point.value,
                    point.resolution_minutes,
                )
            )


def write_issued(
    conn: Connection,
    series_id: str,
    points: Sequence[Point],
    issued_at: datetime,
    retrieved_at: datetime,
) -> int:
    """Insert forecast points from one model run. Returns the number of rows inserted.

    A run already stored is skipped by the primary key, so re-ingesting it inserts nothing.
    """
    _require_aware(issued_at=issued_at, retrieved_at=retrieved_at)
    with _store_errors("write_issued", series_id), conn.transaction(), conn.cursor() as cursor:
        _copy_incoming(cursor, series_id, points, issued_at)
        cursor.execute(
            _INSERT_ISSUED,
            {"series_id": series_id, "issued_at": issued_at, "retrieved_at": retrieved_at},
        )
        inserted = max(cursor.rowcount, 0)
        cursor.execute(_DROP_INCOMING)
    logger.info(
        "%s: %d points, %d rows inserted",
        series_id,
        len(points),
        inserted,
        extra={"series": series_id, "points": len(points), "inserted": inserted},
    )
    return inserted


def write_revisable(
    conn: Connection, series_id: str, points: Sequence[Point], retrieved_at: datetime
) -> WriteSummary:
    """Insert points that are new, or whose value or resolution differs from the latest vintage.

    A new point gets the availability rule's ``available_at``. A revision gets the later of
    ``retrieved_at`` and that time. Identical data inserts nothing.
    """
    _require_aware(retrieved_at=retrieved_at)
    with _store_errors("write_revisable", series_id), conn.transaction(), conn.cursor() as cursor:
        _copy_incoming(cursor, series_id, points, None)
        cursor.execute(_INSERT_REVISABLE, {"series_id": series_id, "retrieved_at": retrieved_at})
        row = cursor.fetchone()
        cursor.execute(_DROP_INCOMING)
    if row is None:
        msg = "the insert statement returned no counts"
        raise RuntimeError(msg)
    new, revised, unchanged, inserted = (int(n) for n in row)
    summary = WriteSummary(new, revised, unchanged, new + revised - inserted)
    logger.info(
        "%s: %d new, %d revised, %d unchanged, %d skipped by conflict",
        series_id,
        summary.new,
        summary.revised,
        summary.unchanged,
        summary.skipped_by_conflict,
        extra={
            "series": series_id,
            "new": summary.new,
            "revised": summary.revised,
            "unchanged": summary.unchanged,
            "skipped_by_conflict": summary.skipped_by_conflict,
        },
    )
    if summary.skipped_by_conflict:
        logger.warning(
            "%s: %d revisions seen before the rule time were not stored and will be stored "
            "by a later ingest",
            series_id,
            summary.skipped_by_conflict,
            extra={"series": series_id, "skipped_by_conflict": summary.skipped_by_conflict},
        )
    return summary


def read_as_of(
    conn: Connection,
    series_ids: Sequence[str],
    start: datetime,
    end: datetime,
    as_of: datetime,
) -> list[Observation]:
    """Return the latest vintage known at ``as_of`` per series and timestamp in ``[start, end)``."""
    _require_aware(start=start, end=end, as_of=as_of)
    with _store_errors("read_as_of", ", ".join(series_ids)), conn.cursor() as cursor:
        cursor.execute(
            _SELECT_AS_OF,
            {"series_ids": list(series_ids), "start": start, "end": end, "as_of": as_of},
        )
        return [Observation(*row) for row in cursor.fetchall()]
