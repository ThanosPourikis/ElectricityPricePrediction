"""A stand-in for ``read_known_at_issue`` that serves generated series, for unit tests.

It applies the rule of the real store: a value is known on day D only if it was published at or
before the issue time of D. It serves one vintage per value: the latest of a series and its
``revision`` that is known on D.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta

import pandas as pd

from epp.store.observations import Connection
from epp.timegrid import MARKET_TZ, day_bounds, issue_time


@dataclass(frozen=True)
class FakeSeries:
    """A series made up of one file per reference day.

    ``resolution`` gives the minutes of the points of a day (the length of the day for a daily
    value), ``value`` the value of the point ``ts`` that is number ``i`` of its day (None: missing)
    and ``published`` when the file of the day is out. ``revision`` is a later version of every
    file, which replaces it for the days whose issue time is after its own ``published``.
    """

    resolution: Callable[[date], int]
    value: Callable[[date, pd.Timestamp, int], float | None]
    published: Callable[[date], datetime]
    revision: FakeSeries | None = None


def local_hour(ts: pd.Timestamp) -> int:
    """Return the Brussels hour of ``ts``."""
    return int(ts.tz_convert(MARKET_TZ).hour)


def fold(ts: pd.Timestamp) -> int:
    """Return 1 for the second occurrence of the repeated autumn hour, else 0."""
    return int(ts.tz_convert(MARKET_TZ).fold)


def fake_read(
    sources: dict[str, FakeSeries],
) -> Callable[..., pd.DataFrame]:
    """Return a function that reads ``sources`` like ``read_known_at_issue``."""

    def read(
        _conn: Connection, series_ids: Sequence[str], days: Sequence[date], *, days_back: int = 0
    ) -> pd.DataFrame:
        rows = []
        for day in days:
            for series_id in series_ids:
                original = sources.get(series_id)
                if original is None:
                    continue
                for back in range(days_back + 1):
                    reference = day - timedelta(days=back)
                    source = original
                    revision = original.revision
                    if revision is not None and revision.published(reference) <= issue_time(day):
                        source = revision
                    if source.published(reference) > issue_time(day):
                        continue
                    start, end = day_bounds(reference, MARKET_TZ)
                    step = source.resolution(reference)
                    stamps = pd.date_range(start, end, freq=f"{step}min", inclusive="left")
                    for i, ts in enumerate(stamps):
                        value = source.value(reference, ts, i)
                        if value is not None:
                            rows.append(
                                (
                                    day,
                                    series_id,
                                    ts,
                                    value,
                                    step,
                                    source.published(reference),
                                )
                            )
        frame = pd.DataFrame(
            rows,
            columns=["day", "series_id", "ts_utc", "value", "resolution_minutes", "available_at"],
        )
        frame["ts_utc"] = pd.to_datetime(frame["ts_utc"], utc=True)
        frame["available_at"] = pd.to_datetime(frame["available_at"], utc=True)
        return frame

    return read
