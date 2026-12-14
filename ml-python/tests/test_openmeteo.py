import json
from datetime import UTC, date, datetime, timedelta
from typing import Any

import httpx
import pytest
from helpers import OPENMETEO, REPO_ROOT

from epp.ingest.openmeteo import (
    CITIES,
    FIRST_RUN,
    SERIES_IDS,
    OpenMeteoClient,
    OpenMeteoError,
    RunNotAvailableError,
    parse_run,
    run_times,
    series_id,
)

RUN = datetime(2025, 10, 25, tzinfo=UTC)
FIXTURE = OPENMETEO / "ecmwf_ifs_run_2025-10-25T0000Z.json"


def test_parse_recorded_run() -> None:
    result = parse_run(FIXTURE.read_bytes(), RUN)
    assert set(result) == set(SERIES_IDS)
    assert len(SERIES_IDS) == 24
    temperature = result[series_id("athens", "temperature_2m")]
    assert len(temperature) == 72
    assert temperature[0].ts_utc == RUN
    assert temperature[0].resolution_minutes == 60
    assert temperature[1].ts_utc - temperature[0].ts_utc == timedelta(hours=1)
    # shortwave_radiation is null at the run's first label and not stored. It is the mean of
    # the hour before its label, so the point for label RUN + 1 h starts at RUN.
    radiation = result[series_id("athens", "shortwave_radiation")]
    assert len(radiation) == 71
    assert radiation[0].ts_utc == RUN


def test_all_recorded_runs_parse() -> None:
    for path in OPENMETEO.glob("*.json"):
        assert len(parse_run(path.read_bytes(), RUN)) == 24


def test_wrong_shape_is_rejected() -> None:
    with pytest.raises(OpenMeteoError, match="expected a list"):
        parse_run(json.dumps({"hourly": {}}), RUN)
    with pytest.raises(OpenMeteoError, match="not valid JSON"):
        parse_run("nope", RUN)


def _mutated_run(edit: Any) -> str:
    body = json.loads(FIXTURE.read_text())
    edit(body[2])  # the third city
    return json.dumps(body)


@pytest.mark.parametrize(
    "edit",
    [
        lambda loc: loc.pop("hourly"),
        lambda loc: loc["hourly"].pop("cloud_cover"),
        lambda loc: loc["hourly"].pop("time"),
        lambda loc: loc["hourly"].update(temperature_2m=None),
        lambda loc: loc["hourly"].update(time=[None]),
        lambda loc: loc["hourly"].update(time=["nonsense"]),
        lambda loc: loc["hourly"]["temperature_2m"].__setitem__(0, float("nan")),
        lambda loc: loc["hourly"]["temperature_2m"].__setitem__(0, float("inf")),
    ],
)
def test_malformed_location_names_the_run_and_city(edit: Any) -> None:
    with pytest.raises(OpenMeteoError, match=r"run 2025-10-25T00:00:00\+00:00: patra"):
        parse_run(_mutated_run(edit), RUN)


def test_location_that_is_not_an_object_is_rejected() -> None:
    body = json.loads(FIXTURE.read_text())
    body[0] = 5
    with pytest.raises(OpenMeteoError, match="athens"):
        parse_run(json.dumps(body), RUN)


def test_series_ids_match_the_migration() -> None:
    sql = (REPO_ROOT / "db" / "migrations" / "20261214000000_observations.sql").read_text()
    in_sql = {
        line.split("'")[1] for line in sql.splitlines() if line.strip().startswith("('openmeteo.")
    }
    assert in_sql == set(SERIES_IDS)


def test_run_times_window_and_clamp() -> None:
    runs = run_times(date(2025, 10, 25), date(2025, 10, 27))
    assert runs[0] == datetime(2025, 10, 23, 0, tzinfo=UTC)
    assert runs[-1] == datetime(2025, 10, 26, 12, tzinfo=UTC)
    assert len(runs) == 8
    early = run_times(date(2024, 3, 14), date(2024, 3, 15))
    assert early[0] == FIRST_RUN
    assert all(r >= FIRST_RUN for r in early)


def test_clamp_is_logged(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level("INFO"):
        run_times(date(2024, 3, 14), date(2024, 3, 15))
    assert "not served" in caplog.text


def test_request_parameters() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, content=FIXTURE.read_bytes())

    client = OpenMeteoClient(transport=httpx.MockTransport(handler), sleep=lambda _s: None)
    client.fetch_raw(RUN)
    params = dict(seen[0].url.params)
    assert params["models"] == "ecmwf_ifs"
    assert params["run"] == "2025-10-25T00:00"
    assert params["forecast_hours"] == "72"
    assert params["wind_speed_unit"] == "ms"
    assert params["timezone"] == "GMT"
    assert params["latitude"].split(",")[0] == "37.98"
    assert len(params["latitude"].split(",")) == len(CITIES)


def test_not_available_run() -> None:
    body = {"error": True, "reason": "The requested model run is not available. Model: x"}
    client = OpenMeteoClient(
        transport=httpx.MockTransport(lambda _r: httpx.Response(400, json=body)),
        sleep=lambda _s: None,
    )
    with pytest.raises(RunNotAvailableError):
        client.fetch_raw(RUN)


def test_other_400_is_an_error() -> None:
    client = OpenMeteoClient(
        transport=httpx.MockTransport(lambda _r: httpx.Response(400, json={"reason": "bad"})),
        sleep=lambda _s: None,
    )
    with pytest.raises(OpenMeteoError, match="HTTP 400"):
        client.fetch_raw(RUN)


def test_other_400_includes_the_reason() -> None:
    client = OpenMeteoClient(
        transport=httpx.MockTransport(
            lambda _r: httpx.Response(400, json={"error": True, "reason": "Latitude out of range"})
        ),
        sleep=lambda _s: None,
    )
    with pytest.raises(OpenMeteoError, match=r"HTTP 400.*Latitude out of range"):
        client.fetch_raw(RUN)
