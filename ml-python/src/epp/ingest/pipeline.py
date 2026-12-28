"""The ingest flow: fetch, parse, check, then write. A failed check writes nothing."""

import logging
from collections.abc import Callable, Sequence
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
        self, label: str, name: str, day: date, parse: Callable[[], dict[str, Vintage]]
    ) -> dict[str, Vintage] | None:
        """Parse a file and check every series of it. A bad file is logged and counted.

        The result is ``None`` for a bad file, so nothing of it is written, however many of its
        series were fine.
        """
        try:
            vintages = parse()
            for series_id, vintage in vintages.items():
                days = (vintage.day, vintage.day + timedelta(days=1))
                run_checks(series_id, vintage.points, *days)
        except (admie.AdmieError, henex.HenexError, DataCheckError) as err:
            self.skipped += 1
            if _is_old(day, self._now()):
                logger.warning("%s: skipped the bad old file %s: %s", label, name, err)
            else:
                logger.exception("%s: skipped the bad file %s", label, name)
                self._recent.append(name)
            return None
        return vintages

    def error(self, label: str) -> str | None:
        """Return an error text if a recent file was bad."""
        if self._recent:
            return f"{label}: {len(self._recent)} bad files, first {self._recent[0]}"
        return None


def _write(
    conn: Connection,
    vintages: dict[str, Vintage],
    retrieved_at: datetime,
    inserted: dict[str, int],
) -> None:
    """Write every series of one file in one transaction and add the rows to ``inserted``."""
    with conn.transaction():
        for series_id, vintage in vintages.items():
            count = write_issued(conn, series_id, vintage.points, vintage.issued_at, retrieved_at)
            inserted[series_id] += count


def _log_series(inserted: dict[str, int], series_ids: Sequence[str], skipped: int) -> None:
    """Log one line per series: the rows inserted and the bad files skipped."""
    for series_id in series_ids:
        logger.info(
            "ingested %s: %d rows inserted, %d bad files skipped",
            series_id,
            inserted[series_id],
            skipped,
            extra={"series": series_id, "inserted": inserted[series_id], "skipped": skipped},
        )


def ingest_henex(  # noqa: PLR0913
    conn: Connection,
    session: LimitedSession,
    start: date,
    end: date,
    data_dir: Path,
    *,
    now: Clock = utc_now,
) -> dict[str, int]:
    """Ingest the day-ahead results files (price and volumes) for the days ``[start, end)``.

    All series of a file are checked first and written in one transaction. ``retrieved_at`` is
    ``now()`` taken right after each file is fetched. A bad file is skipped (see ``_BadFiles``),
    and the run fails after the other files are written if a recent one was bad. A day with no
    file is an error once it is overdue, a warning before. Returns the rows inserted per series.
    """
    inserted = dict.fromkeys(henex.SERIES_IDS, 0)
    got: set[date] = set()
    bad = _BadFiles(now)
    for name, raw in henex.fetch_results(session, start, end, data_dir):
        retrieved_at = now()
        day = date.fromisoformat(name[:8])
        got.add(day)
        parse = partial(henex.parse_results, raw, name)
        if vintages := bad.read(henex.SERIES_ID, name, day, parse):
            _write(conn, vintages, retrieved_at, inserted)
    _log_series(inserted, henex.SERIES_IDS, bad.skipped)
    if error := bad.error(henex.SERIES_ID) or _missing(henex.SERIES_ID, start, end, got, now):
        raise MissingDataError(error)
    return inserted


def ingest_admie(
    conn: Connection,
    session: LimitedSession,
    start: date,
    end: date,
    now: Clock = utc_now,
) -> dict[str, int]:
    """Ingest the published versions of every ADMIE file category for ``[start, end)``.

    The requirements and availability files are only downloaded for the versions published before
    the gate closure (``admie.gate_closure``); a day whose versions are all later still counts as
    published. All series of a file are checked first and written in one transaction. A bad file
    is skipped (see ``_BadFiles``). A recent bad file, and a day with no file once it is overdue
    (a warning before), are errors, raised only after every category was ingested.
    ``retrieved_at`` is ``now()`` taken right after each file is fetched. Returns the rows
    inserted per series.
    """
    inserted = dict.fromkeys((s for c in admie.CATEGORIES.values() for s in c.series_ids), 0)
    errors: list[str] = []
    for name, category in admie.CATEGORIES.items():
        # A category with one series is named by it, as in the logs of the other sources.
        label = category.series_ids[0] if len(category.series_ids) == 1 else name
        bad = _BadFiles(now)
        listed = admie.list_files(session, name, start, end)
        usable = [
            item
            for item in listed
            if not category.before_gate or item.published < admie.gate_closure(item.day)
        ]
        # A day whose versions all came after the gate is published, only not usable.
        got = {item.day for item in listed}
        # Versions already stored are not downloaded again, so a rerun after a stop only
        # fetches what is new. The series of a file are written together, so some of them tell.
        stored = stored_versions(conn, category.stored_by or category.series_ids[:1])
        new = [item for item in usable if (item.day, item.published) not in stored]
        for item, raw in admie.fetch_files(session, new):
            retrieved_at = now()
            file_name = item.url.rsplit("/", 1)[-1]
            parse = partial(category.parse, raw, item)
            if vintages := bad.read(label, file_name, item.day, parse):
                _write(conn, vintages, retrieved_at, inserted)
        _log_series(inserted, category.series_ids, bad.skipped)
        if error := bad.error(label) or _missing(label, start, end, got, now):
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
