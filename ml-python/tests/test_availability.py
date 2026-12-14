from datetime import UTC, datetime, timedelta

import pytest

from epp.ingest.availability import WEATHER_PUBLICATION_DELAY, available_at

PUBLISHED = datetime(2025, 9, 29, 6, 25, tzinfo=UTC)


@pytest.mark.parametrize(
    "series_id", ["admie.load_forecast", "admie.res_forecast", "henex.day_ahead_price"]
)
def test_published_series_are_available_when_the_file_came_out(series_id: str) -> None:
    assert available_at(series_id, PUBLISHED) == PUBLISHED


def test_weather_is_issue_time_plus_delay() -> None:
    run = datetime(2025, 10, 25, 12, tzinfo=UTC)
    series = "openmeteo.ecmwf_ifs.athens.temperature_2m"
    assert available_at(series, run) == run + WEATHER_PUBLICATION_DELAY
    assert timedelta(hours=7) == WEATHER_PUBLICATION_DELAY


def test_unknown_series() -> None:
    with pytest.raises(ValueError, match="no availability rule"):
        available_at("nope", PUBLISHED)
