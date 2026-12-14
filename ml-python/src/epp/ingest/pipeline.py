"""The ingest flow: fetch, parse, check, then write. A failed check writes nothing."""

import logging
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Final

import requests

from epp.errors import EppError
from epp.ingest import admie, henex
from epp.ingest.availability import WEATHER_PUBLICATION_DELAY
from epp.ingest.checks import run_checks
from epp.ingest.openmeteo import OpenMeteoClient, RunNotAvailableError, parse_run, run_times
from epp.store.observations import Connection, write_issued
from epp.timegrid import MARKET_TZ, Point, Vintage, day_bounds, days_between

logger = logging.getLogger(__name__)

# A run that is not served yet is tolerated if it is due less than this long ago, or later.
RUN_GRACE: Final = timedelta(hours=24)
# The file of delivery day D is out this long before D starts (HEnEx about 14:20 and the first
# ADMIE version about 09:25 the day before), with a margin.
PUBLICATION_LEAD: Final = timedelta(hours=8)

Clock = Callable[[], datetime]


def utc_now() -> datetime:
    """Return the current time as a timezone-aware UTC datetime."""
    return datetime.now(UTC)


class MissingDataError(EppError):
    """Files that should have been published for some days are missing."""


# Overdue days older than this are old source gaps: logged, not an error.
GAP_ERROR_WINDOW: Final = timedelta(days=7)


def _missing(label: str, start: date, end: date, got: set[date], now: Clock) -> str | None:
    """Return an error text for recent overdue days with no file, and warn about the rest.

    A day not yet due is skipped. A day older than ``GAP_ERROR_WINDOW`` is a gap the source
    never filled (ADMIE has some), so it is a warning and does not fail a backfill.
    """
    moment = now()
    overdue: list[date] = []
    for day in (d for d in days_between(start, end) if d not in got):
        due = day_bounds(day, MARKET_TZ)[0] - PUBLICATION_LEAD + RUN_GRACE
        if due >= moment:
            logger.warning("%s: no file for %s yet, skipped", label, day.isoformat())
        elif due + GAP_ERROR_WINDOW >= moment:
            overdue.append(day)
        else:
            logger.warning("%s: the source has no file for %s", label, day.isoformat())
    if overdue:
        return f"{label}: no file for {len(overdue)} days, first {overdue[0].isoformat()}"
    return None


def _write_vintage(
    conn: Connection, series_id: str, vintage: Vintage, retrieved_at: datetime
) -> int:
    """Check one published file, then write it as a vintage. A failed check writes nothing."""
    run_checks(series_id, vintage.points, vintage.day, vintage.day + timedelta(days=1))
    return write_issued(conn, series_id, vintage.points, vintage.issued_at, retrieved_at)


def ingest_henex(  # noqa: PLR0913
    conn: Connection,
    session: requests.Session,
    start: date,
    end: date,
    data_dir: Path,
    *,
    now: Clock = utc_now,
) -> dict[str, int]:
    """Ingest the day-ahead price files for the delivery days ``[start, end)``.

    ``retrieved_at`` is ``now()`` taken right after each file is fetched. Files written before
    a failed check stay. A day with no file is an error once it is overdue, a warning before.
    Returns the rows inserted per series.
    """
    inserted = 0
    got: set[date] = set()
    for name, raw in henex.fetch_results(session, start, end, data_dir):
        retrieved_at = now()
        vintage = henex.parse_results(raw, name)
        got.add(vintage.day)
        inserted += _write_vintage(conn, henex.SERIES_ID, vintage, retrieved_at)
    logger.info(
        "ingested %s: %d rows inserted",
        henex.SERIES_ID,
        inserted,
        extra={"series": henex.SERIES_ID, "inserted": inserted},
    )
    if error := _missing(henex.SERIES_ID, start, end, got, now):
        raise MissingDataError(error)
    return {henex.SERIES_ID: inserted}


def ingest_admie(
    conn: Connection,
    session: requests.Session,
    start: date,
    end: date,
    now: Clock = utc_now,
) -> dict[str, int]:
    """Ingest every published version of the load and RES forecasts for ``[start, end)``.

    A day with no file is an error once it is overdue, a warning before, but only after both
    categories were ingested. ``retrieved_at`` is ``now()`` taken right after each file is
    fetched. Returns the rows inserted per series.
    """
    inserted: dict[str, int] = {}
    errors: list[str] = []
    for category, series_id in admie.CATEGORIES.items():
        got: set[date] = set()
        inserted[series_id] = 0
        listed = admie.list_files(session, category, start, end)
        for item, raw in admie.fetch_files(session, listed):
            retrieved_at = now()
            vintage = admie.parse_forecast(raw, item)
            got.add(vintage.day)
            inserted[series_id] += _write_vintage(conn, series_id, vintage, retrieved_at)
        logger.info(
            "ingested %s: %d rows inserted",
            series_id,
            inserted[series_id],
            extra={"series": series_id, "inserted": inserted[series_id]},
        )
        if error := _missing(series_id, start, end, got, now):
            errors.append(error)
    if errors:
        raise MissingDataError("; ".join(errors))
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
