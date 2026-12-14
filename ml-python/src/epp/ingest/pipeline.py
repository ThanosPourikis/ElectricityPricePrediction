"""The ingest flow: fetch, parse, check, then write. A failed check writes nothing."""

import logging
from datetime import date, datetime, timedelta
from typing import Final

from epp.ingest.availability import WEATHER_PUBLICATION_DELAY
from epp.ingest.checks import run_checks
from epp.ingest.entsoe import QUERIES, EntsoeClient, describe_query, month_chunks, parse_document
from epp.ingest.openmeteo import OpenMeteoClient, RunNotAvailableError, parse_run, run_times
from epp.store.observations import Connection, write_issued, write_revisable
from epp.timegrid import Point

logger = logging.getLogger(__name__)

# A run that is not served yet is tolerated if it is due less than this long ago, or later.
RUN_GRACE: Final = timedelta(hours=24)


def ingest_entsoe(
    conn: Connection, client: EntsoeClient, start: date, end: date, now: datetime
) -> dict[str, int]:
    """Ingest the four ENTSO-E series for the delivery days ``[start, end)``.

    Returns the rows inserted per series.
    """
    inserted: dict[str, int] = dict.fromkeys(QUERIES, 0)
    for series_id in QUERIES:
        for chunk_start, chunk_end in month_chunks(start, end):
            raw = client.fetch_raw(series_id, chunk_start, chunk_end)
            points = parse_document(raw, describe_query(series_id, chunk_start, chunk_end))
            run_checks(series_id, points, chunk_start, chunk_end)
            summary = write_revisable(conn, series_id, points, now)
            inserted[series_id] += summary.inserted
        logger.info(
            "ingested %s: %d rows inserted",
            series_id,
            inserted[series_id],
            extra={"series": series_id, "inserted": inserted[series_id]},
        )
    return inserted


def ingest_openmeteo(
    conn: Connection, client: OpenMeteoClient, start: date, end: date, now: datetime
) -> dict[str, int]:
    """Ingest the 00 and 12 UTC runs for the delivery days ``[start, end)``.

    Returns the rows inserted per series.
    """
    inserted: dict[str, int] = {}
    for run in run_times(start, end):
        try:
            raw = client.fetch_raw(run)
        except RunNotAvailableError:
            if run + WEATHER_PUBLICATION_DELAY > now - RUN_GRACE:
                logger.warning(
                    "model run not published yet, skipped", extra={"run": run.isoformat()}
                )
                continue
            raise
        by_series: dict[str, list[Point]] = parse_run(raw, run)
        for series_id, points in by_series.items():
            run_checks(series_id, points, start, end)
        with conn.transaction():
            for series_id, points in by_series.items():
                count = write_issued(conn, series_id, points, run, now)
                inserted[series_id] = inserted.get(series_id, 0) + count
    for series_id, count in inserted.items():
        logger.info(
            "ingested %s: %d rows inserted",
            series_id,
            count,
            extra={"series": series_id, "inserted": count},
        )
    return inserted
