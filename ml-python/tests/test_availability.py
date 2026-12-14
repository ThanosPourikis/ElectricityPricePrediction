from datetime import UTC, datetime, timedelta

import pytest

from epp.ingest.availability import WEATHER_PUBLICATION_DELAY, available_at
from epp.ingest.entsoe import LOAD_SERIES, PRICE_SERIES, SOLAR_SERIES, WIND_ONSHORE_SERIES


def _utc(year: int, month: int, day: int, hour: int = 0, minute: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=UTC)


# Delivery day 2025-09-30 (Brussels, UTC+2): D-1 local time minus two hours.
@pytest.mark.parametrize(
    ("series_id", "expected"),
    [
        (PRICE_SERIES, _utc(2025, 9, 29, 11)),
        (LOAD_SERIES, _utc(2025, 9, 29, 8)),
        (SOLAR_SERIES, _utc(2025, 9, 29, 16)),
        (WIND_ONSHORE_SERIES, _utc(2025, 9, 29, 16)),
    ],
)
def test_entsoe_rules_summer(series_id: str, expected: datetime) -> None:
    assert available_at(series_id, _utc(2025, 9, 30, 5)) == expected


def test_rule_uses_brussels_day_not_utc_day() -> None:
    # 2025-09-29T22:00Z is 00:00 on 2025-09-30 in Brussels: same delivery day.
    assert available_at(PRICE_SERIES, _utc(2025, 9, 29, 22)) == _utc(2025, 9, 29, 11)
    assert available_at(PRICE_SERIES, _utc(2025, 9, 30, 21, 45)) == _utc(2025, 9, 29, 11)


def test_dst_end_day() -> None:
    # Delivery 2025-10-26 (25 h). D-1 is still summer time (UTC+2).
    assert available_at(PRICE_SERIES, _utc(2025, 10, 25, 22)) == _utc(2025, 10, 25, 11)
    assert available_at(PRICE_SERIES, _utc(2025, 10, 26, 22)) == _utc(2025, 10, 25, 11)


def test_day_after_dst_end_uses_winter_offset() -> None:
    # Delivery 2025-10-27, D-1 is 2025-10-26 (UTC+1): 13:00 local is 12:00 UTC.
    assert available_at(PRICE_SERIES, _utc(2025, 10, 27, 10)) == _utc(2025, 10, 26, 12)


def test_dst_start_day() -> None:
    # Delivery 2026-03-29 (23 h). D-1 is winter time (UTC+1).
    assert available_at(PRICE_SERIES, _utc(2026, 3, 28, 23)) == _utc(2026, 3, 28, 12)
    assert available_at(LOAD_SERIES, _utc(2026, 3, 29, 21)) == _utc(2026, 3, 28, 9)


def test_day_after_dst_start_uses_summer_offset() -> None:
    assert available_at(SOLAR_SERIES, _utc(2026, 3, 30, 10)) == _utc(2026, 3, 29, 16)


def test_weather_is_issue_time_plus_delay() -> None:
    run = _utc(2025, 10, 25, 12)
    series = "openmeteo.ecmwf_ifs.athens.temperature_2m"
    assert available_at(series, _utc(2025, 10, 26, 3), run) == run + WEATHER_PUBLICATION_DELAY
    assert timedelta(hours=7) == WEATHER_PUBLICATION_DELAY


def test_weather_needs_issued_at() -> None:
    with pytest.raises(ValueError, match="needs issued_at"):
        available_at("openmeteo.ecmwf_ifs.athens.temperature_2m", _utc(2025, 10, 26))


def test_unknown_series() -> None:
    with pytest.raises(ValueError, match="no availability rule"):
        available_at("nope", _utc(2025, 10, 26))
