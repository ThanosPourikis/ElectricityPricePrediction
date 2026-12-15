import itertools
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from hypothesis import given
from hypothesis import strategies as st

from epp.timegrid import (
    MARKET_TZ,
    Point,
    day_bounds,
    delivery_day,
    expand_to_quarter_hours,
    issue_time,
)

ATHENS = ZoneInfo("Europe/Athens")
ZONES = st.sampled_from([MARKET_TZ, ATHENS])
DAYS = st.dates(min_value=date(2020, 1, 1), max_value=date(2035, 12, 31))


@given(day=DAYS, tz=ZONES)
def test_day_length_and_quarter_hours(day: date, tz: ZoneInfo) -> None:
    start, end = day_bounds(day, tz)
    length = end - start
    assert length in (timedelta(hours=23), timedelta(hours=24), timedelta(hours=25))
    assert length // timedelta(minutes=15) in (92, 96, 100)
    assert start.utcoffset() == timedelta(0)


@given(day=DAYS, tz=ZONES)
def test_delivery_day_matches_bounds(day: date, tz: ZoneInfo) -> None:
    start, end = day_bounds(day, tz)
    assert delivery_day(start, tz) == day
    assert delivery_day(end - timedelta(seconds=1), tz) == day
    assert delivery_day(end, tz) == day + timedelta(days=1)


@given(
    start=st.datetimes(
        min_value=datetime(2020, 1, 1),  # noqa: DTZ001
        max_value=datetime(2035, 1, 1),  # noqa: DTZ001
        timezones=st.just(UTC),
    ),
    resolution=st.sampled_from([15, 30, 60]),
    count=st.integers(min_value=1, max_value=30),
    value=st.floats(allow_nan=False, allow_infinity=False),
)
def test_expansion_keeps_values_and_span(
    start: datetime, resolution: int, count: int, value: float
) -> None:
    step = timedelta(minutes=resolution)
    points = [Point(start + i * step, value, resolution) for i in range(count)]
    expanded = expand_to_quarter_hours(points)
    assert len(expanded) == count * resolution // 15
    assert all(p.value == value and p.resolution_minutes == 15 for p in expanded)
    assert expanded[0].ts_utc == start
    assert expanded[-1].ts_utc + timedelta(minutes=15) == start + count * step
    gaps = {b.ts_utc - a.ts_utc for a, b in itertools.pairwise(expanded)}
    assert gaps <= {timedelta(minutes=15)}


def test_hourly_count_quadruples() -> None:
    start = datetime(2025, 9, 30, 22, tzinfo=UTC)
    points = [Point(start + timedelta(hours=i), float(i), 60) for i in range(24)]
    assert len(expand_to_quarter_hours(points)) == 96


def test_expansion_rejects_odd_resolution() -> None:
    with pytest.raises(ValueError, match="multiple of 15"):
        expand_to_quarter_hours([Point(datetime(2025, 1, 1, tzinfo=UTC), 1.0, 20)])


def test_delivery_day_rejects_naive() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        delivery_day(datetime(2025, 1, 1), MARKET_TZ)  # noqa: DTZ001


@pytest.mark.parametrize(
    ("day", "quarter_hours"),
    [(date(2025, 10, 26), 100), (date(2026, 3, 29), 92), (date(2025, 10, 1), 96)],
)
@pytest.mark.parametrize("tz", [MARKET_TZ, ATHENS])
def test_explicit_days(day: date, quarter_hours: int, tz: ZoneInfo) -> None:
    start, end = day_bounds(day, tz)
    assert (end - start) // timedelta(minutes=15) == quarter_hours


def test_brussels_and_athens_boundaries_differ_by_one_hour() -> None:
    brussels = day_bounds(date(2025, 10, 1), MARKET_TZ)[0]
    athens = day_bounds(date(2025, 10, 1), ATHENS)[0]
    assert brussels - athens == timedelta(hours=1)


def test_issue_time_follows_athens_clock_changes() -> None:
    assert issue_time(date(2025, 1, 15)) == datetime(2025, 1, 14, 8, tzinfo=UTC)
    assert issue_time(date(2025, 7, 15)) == datetime(2025, 7, 14, 7, tzinfo=UTC)
    # Issued on the day of the change, after it happened.
    assert issue_time(date(2025, 3, 31)) == datetime(2025, 3, 30, 7, tzinfo=UTC)
