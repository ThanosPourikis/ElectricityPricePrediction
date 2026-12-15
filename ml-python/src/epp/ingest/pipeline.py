"""The ingest flow: fetch, parse, check, then write. A failed check writes nothing."""

import logging
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Final

from epp.errors import EppError
from epp.ingest import admie, henex
from epp.ingest.availability import WEATHER_PUBLICATION_DELAY
from epp.ingest.checks import DataCheckError, run_checks
from epp.ingest.openmeteo import (
    SERIES_IDS,
    OpenMeteoClient,
    RunNotAvailableError,
    parse_run,
    run_times,
)
from epp.ingest.web import LimitedSession
from epp.store.observations import Connection, stored_runs, stored_versions, write_issued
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


# Overdue days older than this are old source problems: logged, not an error.
GAP_ERROR_WINDOW: Final = timedelta(days=7)


def _due(day: date) -> datetime:
    return day_bounds(day, MARKET_TZ)[0] - PUBLICATION_LEAD + RUN_GRACE


def _is_old(day: date, moment: datetime) -> bool:
    """Whether ``day`` is overdue by more than ``GAP_ERROR_WINDOW``, so only a warning is due."""
    return _due(day) + GAP_ERROR_WINDOW < moment


def _missing(label: str, start: date, end: date, got: set[date], now: Clock) -> str | None:
    """Return an error text for recent overdue days with no file, and warn about the rest.

    A day not yet due is skipped. A day older than ``GAP_ERROR_WINDOW`` is a gap the source
    never filled (ADMIE has some), so it is a warning and does not fail a backfill.
    """
    moment = now()
    overdue: list[date] = []
    for day in (d for d in days_between(start, end) if d not in got):
        if _due(day) >= moment:
            logger.warning("%s: no file for %s yet, skipped", label, day.isoformat())
        elif not _is_old(day, moment):
            overdue.append(day)
        else:
            logger.warning("%s: the source has no file for %s", label, day.isoformat())
    if overdue:
        return f"{label}: no file for {len(overdue)} days, first {overdue[0].isoformat()}"
    return None


class _BadFiles:
    """Source files that cannot be used, skipped so the other files still get written.

    A bad file of a day overdue by more than ``GAP_ERROR_WINDOW`` (ADMIE published one with the
    data of another day) is a warning. A recent one is an error, reported by ``error`` once the
    other files are written.
    """

    def __init__(self, now: Clock) -> None:
        self._now = now
        self._recent: list[str] = []
        self.skipped = 0

    def read(
        self, series_id: str, name: str, day: date, parse: Callable[[], Vintage]
    ) -> Vintage | None:
        """Parse and check one file. A bad file is logged and counted and gives ``None``."""
        try:
            vintage = parse()
            run_checks(series_id, vintage.points, vintage.day, vintage.day + timedelta(days=1))
        except (admie.AdmieError, henex.HenexError, DataCheckError) as err:
            self.skipped += 1
            if _is_old(day, self._now()):
                logger.warning("%s: skipped the bad old file %s: %s", series_id, name, err)
            else:
                logger.exception("%s: skipped the bad file %s", series_id, name)
                self._recent.append(name)
            return None
        return vintage

    def error(self, series_id: str) -> str | None:
        """Return an error text if a recent file was bad."""
        if self._recent:
            return f"{series_id}: {len(self._recent)} bad files, first {self._recent[0]}"
        return None


def ingest_henex(  # noqa: PLR0913
    conn: Connection,
    session: LimitedSession,
    start: date,
    end: date,
    data_dir: Path,
    *,
    now: Clock = utc_now,
) -> dict[str, int]:
    """Ingest the day-ahead price files for the delivery days ``[start, end)``.

    ``retrieved_at`` is ``now()`` taken right after each file is fetched. A bad file is skipped
    (see ``_BadFiles``), and the run fails after the other files are written if a recent one was
    bad. A day with no file is an error once it is overdue, a warning before. Returns the rows
    inserted per series.
    """
    inserted = 0
    got: set[date] = set()
    bad = _BadFiles(now)
    for name, raw in henex.fetch_results(session, start, end, data_dir):
        retrieved_at = now()
        day = date.fromisoformat(name[:8])
        got.add(day)
        parse = partial(henex.parse_results, raw, name)
        if vintage := bad.read(henex.SERIES_ID, name, day, parse):
            points, issued_at = vintage.points, vintage.issued_at
            inserted += write_issued(conn, henex.SERIES_ID, points, issued_at, retrieved_at)
    logger.info(
        "ingested %s: %d rows inserted, %d bad files skipped",
        henex.SERIES_ID,
        inserted,
        bad.skipped,
        extra={"series": henex.SERIES_ID, "inserted": inserted, "skipped": bad.skipped},
    )
    if error := bad.error(henex.SERIES_ID) or _missing(henex.SERIES_ID, start, end, got, now):
        raise MissingDataError(error)
    return {henex.SERIES_ID: inserted}


def ingest_admie(
    conn: Connection,
    session: LimitedSession,
    start: date,
    end: date,
    now: Clock = utc_now,
) -> dict[str, int]:
    """Ingest every published version of the load and RES forecasts for ``[start, end)``.

    A bad file is skipped (see ``_BadFiles``). A recent bad file, and a day with no file once it
    is overdue (a warning before), are errors, raised only after both categories were ingested.
    ``retrieved_at`` is ``now()`` taken right after each file is fetched. Returns the rows
    inserted per series.
    """
    inserted: dict[str, int] = {}
    errors: list[str] = []
    for category, series_id in admie.CATEGORIES.items():
        got: set[date] = set()
        inserted[series_id] = 0
        bad = _BadFiles(now)
        listed = admie.list_files(session, category, start, end)
        # Versions already stored are not downloaded again, so a rerun after a stop only
        # fetches what is new.
        stored = stored_versions(conn, series_id)
        got.update(item.day for item in listed if (item.day, item.published) in stored)
        new = [item for item in listed if (item.day, item.published) not in stored]
        for item, raw in admie.fetch_files(session, new):
            retrieved_at = now()
            got.add(item.day)
            name = item.url.rsplit("/", 1)[-1]
            if vintage := bad.read(
                series_id, name, item.day, partial(admie.parse_forecast, raw, item)
            ):
                points, issued_at = vintage.points, vintage.issued_at
                inserted[series_id] += write_issued(
                    conn, series_id, points, issued_at, retrieved_at
                )
        logger.info(
            "ingested %s: %d rows inserted, %d bad files skipped",
            series_id,
            inserted[series_id],
            bad.skipped,
            extra={"series": series_id, "inserted": inserted[series_id], "skipped": bad.skipped},
        )
        if error := bad.error(series_id) or _missing(series_id, start, end, got, now):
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

    Runs already stored are not downloaded again, so a rerun after a stop only fetches what is
    missing. ``retrieved_at`` is ``now()`` taken right after each successful fetch. Returns the
    rows inserted per series.
    """
    inserted: dict[str, int] = {}
    runs = run_times(start, end)
    stored = stored_runs(conn, SERIES_IDS)
    new = [run for run in runs if run not in stored]
    logger.info("openmeteo: %d of %d runs already stored", len(runs) - len(new), len(runs))
    for run in new:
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
