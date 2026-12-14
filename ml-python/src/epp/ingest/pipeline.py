"""The ingest flow: fetch, parse, check, then write. A failed check writes nothing."""

import logging
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Final

from epp.ingest.availability import WEATHER_PUBLICATION_DELAY
from epp.ingest.checks import run_checks
from epp.ingest.entsoe import (
    QUERIES,
    EntsoeClient,
    describe_query,
    month_chunks,
    parse_document,
    window_bounds,
)
from epp.ingest.openmeteo import OpenMeteoClient, RunNotAvailableError, parse_run, run_times
from epp.store.observations import Connection, write_issued, write_revisable
from epp.timegrid import Point

logger = logging.getLogger(__name__)

# A run that is not served yet is tolerated if it is due less than this long ago, or later.
RUN_GRACE: Final = timedelta(hours=24)

Clock = Callable[[], datetime]


def utc_now() -> datetime:
    """Return the current time as a timezone-aware UTC datetime."""
    return datetime.now(UTC)


def ingest_entsoe(
    conn: Connection,
    client: EntsoeClient,
    start: date,
    end: date,
    now: Clock = utc_now,
) -> dict[str, int]:
    """Ingest the four ENTSO-E series for the delivery days ``[start, end)``.

    ``retrieved_at`` is ``now()`` taken right after each successful fetch. Points outside the
    requested chunk (ENTSO-E may return partial days around it) are dropped before the checks
    and the write. Returns the rows inserted per series.
    """
    inserted: dict[str, int] = dict.fromkeys(QUERIES, 0)
    for series_id in QUERIES:
        for chunk_start, chunk_end in month_chunks(start, end):
            raw = client.fetch_raw(series_id, chunk_start, chunk_end)
            retrieved_at = now()
            parsed = parse_document(raw, describe_query(series_id, chunk_start, chunk_end))
            period_start, period_end = window_bounds(chunk_start, chunk_end)
            points = [p for p in parsed if period_start <= p.ts_utc < period_end]
            if len(points) < len(parsed):
                logger.info(
                    "%s: dropped %d points outside %s to %s",
                    series_id,
                    len(parsed) - len(points),
                    period_start.isoformat(),
                    period_end.isoformat(),
                    extra={"series": series_id, "dropped": len(parsed) - len(points)},
                )
            run_checks(series_id, points, chunk_start, chunk_end)
            summary = write_revisable(conn, series_id, points, retrieved_at)
            inserted[series_id] += summary.inserted
        logger.info(
            "ingested %s: %d rows inserted",
            series_id,
            inserted[series_id],
            extra={"series": series_id, "inserted": inserted[series_id]},
        )
    return inserted


def ingest_openmeteo(
    conn: Connection,
    client: OpenMeteoClient,
    start: date,
    end: date,
    now: Clock = utc_now,
) -> dict[str, int]:
    """Ingest the 00 and 12 UTC runs for the delivery days ``[start, end)``.

    ``retrieved_at`` is ``now()`` taken right after each successful fetch. Returns the rows
    inserted per series.
    """
    inserted: dict[str, int] = {}
    for run in run_times(start, end):
        try:
            raw = client.fetch_raw(run)
        except RunNotAvailableError:
            if run + WEATHER_PUBLICATION_DELAY > now() - RUN_GRACE:
                logger.warning(
                    "model run not published yet, skipped", extra={"run": run.isoformat()}
                )
                continue
            raise
        retrieved_at = now()
        by_series: dict[str, list[Point]] = parse_run(raw, run)
        for series_id, points in by_series.items():
            run_checks(series_id, points, start, end)
        with conn.transaction():
            for series_id, points in by_series.items():
                count = write_issued(conn, series_id, points, run, retrieved_at)
                inserted[series_id] = inserted.get(series_id, 0) + count
    for series_id, count in inserted.items():
        logger.info(
            "ingested %s: %d rows inserted",
            series_id,
            count,
            extra={"series": series_id, "inserted": count},
        )
    return inserted
