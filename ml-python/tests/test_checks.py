from datetime import UTC, date, datetime, timedelta

import pytest

from epp.ingest.checks import (
    PRICE_MAX,
    PRICE_MIN,
    DataCheckError,
    check_coverage,
    check_no_duplicates,
    check_price_limits,
    run_checks,
)
from epp.ingest.henex import SERIES_ID as PRICE_SERIES
from epp.timegrid import MARKET_TZ, Point, day_bounds

LOAD_SERIES = "admie.load_forecast"


def _day(day: date, minutes: int, value: float = 50.0) -> list[Point]:
    start, end = day_bounds(day, MARKET_TZ)
    step = timedelta(minutes=minutes)
    return [Point(start + i * step, value, minutes) for i in range((end - start) // step)]


@pytest.mark.parametrize(
    ("day", "minutes", "count"),
    [
        (date(2025, 10, 1), 15, 96),
        (date(2025, 10, 26), 15, 100),
        (date(2026, 3, 29), 15, 92),
        (date(2025, 9, 30), 30, 48),
        (date(2025, 10, 26), 30, 50),
        (date(2023, 3, 26), 30, 46),
        (date(2025, 9, 30), 60, 24),
        (date(2025, 10, 26), 60, 25),
        (date(2026, 3, 29), 60, 23),
    ],
)
def test_full_days_pass(day: date, minutes: int, count: int) -> None:
    points = _day(day, minutes)
    assert len(points) == count
    check_coverage(PRICE_SERIES, points, day, day + timedelta(days=1))


def test_mixed_resolution_day_passes() -> None:
    day = date(2025, 10, 1)
    points = _day(day, 60)
    first = points[0]
    mixed = [Point(first.ts_utc + timedelta(minutes=15 * i), 1.0, 15) for i in range(4)]
    check_coverage(PRICE_SERIES, [*mixed, *points[1:]], day, day + timedelta(days=1))


def test_missing_point_is_a_gap() -> None:
    day = date(2025, 10, 1)
    points = _day(day, 15)
    del points[10]
    with pytest.raises(DataCheckError, match="gap") as excinfo:
        check_coverage(PRICE_SERIES, points, day, day + timedelta(days=1))
    assert excinfo.value.day == day
    assert excinfo.value.series_id == PRICE_SERIES


def test_missing_last_point_is_a_gap() -> None:
    day = date(2025, 10, 1)
    with pytest.raises(DataCheckError, match="gap"):
        check_coverage(PRICE_SERIES, _day(day, 15)[:-1], day, day + timedelta(days=1))


def test_empty_day_is_a_gap() -> None:
    with pytest.raises(DataCheckError, match="gap"):
        check_coverage(PRICE_SERIES, [], date(2025, 10, 1), date(2025, 10, 2))


def test_overlap() -> None:
    day = date(2025, 10, 1)
    points = _day(day, 60)
    points.insert(1, Point(points[0].ts_utc + timedelta(minutes=30), 1.0, 60))
    with pytest.raises(DataCheckError, match="overlap"):
        check_coverage(PRICE_SERIES, points, day, day + timedelta(days=1))


def test_wrong_day_length_is_rejected() -> None:
    # 24 hourly points on the 25 hour day leave a gap.
    day = date(2025, 10, 26)
    with pytest.raises(DataCheckError, match="gap"):
        check_coverage(PRICE_SERIES, _day(day, 60)[:24], day, day + timedelta(days=1))


def test_duplicates() -> None:
    points = _day(date(2025, 10, 1), 60)
    with pytest.raises(DataCheckError, match="duplicate"):
        check_no_duplicates(PRICE_SERIES, [*points, points[3]])


@pytest.mark.parametrize("value", [PRICE_MIN - 0.01, PRICE_MAX + 0.01])
def test_price_outside_limits(value: float) -> None:
    point = Point(datetime(2025, 10, 1, 5, tzinfo=UTC), value, 60)
    with pytest.raises(DataCheckError, match="outside the limits"):
        check_price_limits(PRICE_SERIES, [point])


def test_price_at_limits_passes() -> None:
    points = [
        Point(datetime(2025, 10, 1, h, tzinfo=UTC), v, 60)
        for h, v in [(1, PRICE_MIN), (2, PRICE_MAX)]
    ]
    check_price_limits(PRICE_SERIES, points)


def test_run_checks_logs_and_raises(caplog: pytest.LogCaptureFixture) -> None:
    day = date(2025, 10, 1)
    with caplog.at_level("ERROR"), pytest.raises(DataCheckError):
        run_checks(LOAD_SERIES, _day(day, 60)[:-1], day, day + timedelta(days=1))
    assert "data check failed" in caplog.text


def test_weather_checks_duplicates_only() -> None:
    series = "openmeteo.ecmwf_ifs.athens.temperature_2m"
    points = [Point(datetime(2025, 10, 1, h, tzinfo=UTC), 99999.0, 60) for h in (0, 5)]
    run_checks(series, points, date(2025, 10, 1), date(2025, 10, 2))
    with pytest.raises(DataCheckError, match="duplicate"):
        run_checks(series, [*points, points[0]], date(2025, 10, 1), date(2025, 10, 2))
