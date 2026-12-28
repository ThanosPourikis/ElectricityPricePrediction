"""Generated history of every input series of every feature group, for the database tests.

Rows go in with ``COPY`` and the availability rules of ``epp.ingest.availability``, so a test can
fill months of data in a second or two. The values are made up: only the timing is realistic.
"""

from collections.abc import Callable, Iterator, Sequence
from datetime import UTC, date, datetime, time, timedelta

import numpy as np
import numpy.typing as npt

from epp.features import GROUPS
from epp.ingest import admie, henex, openmeteo
from epp.ingest.availability import available_at
from epp.store.observations import Connection, Snapshot
from epp.timegrid import MARKET_TZ, day_bounds, days_between, issue_time

MTU = date(2025, 10, 1)
PRICE = henex.SERIES_ID
FORECASTS = (admie.LOAD_FORECAST_SERIES, admie.RES_FORECAST_SERIES)
REQUIREMENTS = GROUPS["requirements"].series
AVAILABILITY = GROUPS["availability"].series
HENEX = GROUPS["henex"].series
WEATHER = openmeteo.SERIES_IDS
# Every series that a feature group reads.
INPUTS = tuple(dict.fromkeys(s for group in GROUPS.values() for s in group.series))
# The series LEAR reads: the price, and the load and RES forecasts with their ISP copies.
LEAR_INPUTS = (PRICE, *FORECASTS, admie.LOAD_ISP_SERIES, admie.RES_ISP_SERIES)

# A cut-off after every row the tests store: the snapshot then filters nothing out.
FAR_FUTURE = datetime(2100, 1, 1, tzinfo=UTC)

# series, ts_utc, available_at, value, resolution_minutes, issued_at, retrieved_at
Row = tuple[str, datetime, datetime, float, int, datetime, datetime]
_COPY = (
    "COPY observation (series_id, ts_utc, available_at, value, resolution_minutes, issued_at, "
    "retrieved_at) FROM STDIN"
)


def resolution(series: str, day: date) -> int:
    """Return the minutes of the points of ``series`` on ``day`` (the day length if daily)."""
    start, end = day_bounds(day, MARKET_TZ)
    if series in AVAILABILITY:
        return int((end - start) / timedelta(minutes=1))
    if series in WEATHER:
        return 60
    if series in REQUIREMENTS:
        return 15 if day >= MTU else 30
    return 15 if day >= MTU else 60


def issued(series: str, day: date) -> datetime:
    """Return when the file of ``series`` for ``day`` comes out, in the real order of events."""
    ten = issue_time(day)
    if series in WEATHER:
        # The 12 UTC run two days before, known at 19 UTC (never exactly at an issue time).
        return datetime.combine(day - timedelta(days=2), time(12), tzinfo=UTC)
    if series == PRICE or series in HENEX:
        return ten + timedelta(hours=4, minutes=20)
    if series in FORECASTS:
        return ten - timedelta(minutes=40)
    return ten - timedelta(minutes=20)


def vintage(
    series: str, day: date, issued_at: datetime, value: Callable[[int], float]
) -> Iterator[Row]:
    """Yield the rows of one file of ``series`` for ``day``; ``value`` gets the point number."""
    start, end = day_bounds(day, MARKET_TZ)
    step = resolution(series, day)
    count = int((end - start) / timedelta(minutes=step))
    available = available_at(series, issued_at)
    for i in range(count):
        yield (
            series,
            start + timedelta(minutes=step * i),
            available,
            value(i),
            step,
            issued_at,
            issued_at,
        )


def _pick(values: npt.NDArray[np.float64]) -> Callable[[int], float]:
    """Return the function that gives point number i of ``values``."""
    return lambda i: float(values[i])


def history(first: date, end: date, seed: int = 0, only: Sequence[str] = INPUTS) -> Iterator[Row]:
    """Yield made-up values of the series ``only`` for the delivery days ``[first, end)``.

    The values of a series do not depend on which others are asked for.
    """
    rng = np.random.default_rng(seed)
    for day in days_between(first, end):
        weekly = 10 * np.sin(2 * np.pi * day.toordinal() / 7)
        for j, series in enumerate(INPUTS):
            values = rng.normal(100.0 + 10 * j, 10.0, 100)
            noise = rng.normal(0, 5, 100) if series == PRICE else 0.0
            if series not in only:
                continue
            if series == PRICE:
                hours = np.arange(100) * resolution(series, day) / 60
                values = 80 + 30 * np.sin(2 * np.pi * hours / 24) + weekly + noise
            yield from vintage(series, day, issued(series, day), _pick(values))


def later_vintages(first: date, end: date, issued_at: datetime, value: float) -> Iterator[Row]:
    """Yield a vintage of every input series for ``[first, end)`` that came out at ``issued_at``.

    The values are ``value`` + the point number, very different from the history.
    """
    for day in days_between(first, end):
        for series in INPUTS:
            yield from vintage(series, day, issued_at, lambda i: value + i)


def store(conn: Connection, rows: Iterator[Row]) -> None:
    """Insert ``rows`` in one ``COPY``."""
    with conn.cursor() as cursor, cursor.copy(_COPY) as copy:
        for row in rows:
            copy.write_row(row)


def snapshot(conn: Connection, cutoff: datetime = FAR_FUTURE) -> Snapshot:
    """Return the data of ``conn`` as retrieved by ``cutoff`` (default: all of it)."""
    return Snapshot(conn, cutoff)
