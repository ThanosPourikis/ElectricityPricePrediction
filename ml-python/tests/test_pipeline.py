"""The ingest flow with the database writes replaced by recorders."""

import json
from collections.abc import Sequence
from contextlib import nullcontext
from datetime import UTC, date, datetime
from typing import Any

import httpx
import pytest
from helpers import OPENMETEO, SYNTHETIC
from pydantic import SecretStr

from epp.ingest import pipeline
from epp.ingest.checks import DataCheckError
from epp.ingest.entsoe import PRICE_SERIES, QUERIES, EntsoeClient, NoDataError
from epp.ingest.openmeteo import OpenMeteoClient, RunNotAvailableError
from epp.store.observations import Connection, WriteSummary
from epp.timegrid import Point

NOW = datetime(2026, 12, 14, 12, tzinfo=UTC)
DAY = date(2026, 3, 29)


class FakeConn:
    def transaction(self) -> Any:
        return nullcontext()


def _conn() -> Connection:
    return FakeConn()  # type: ignore[return-value]


def _entsoe_handler(request: httpx.Request) -> httpx.Response:
    params = request.url.params
    name = {
        "A44": "price_dst_start_2026-03-29.xml",
        "A65": "load_dst_start_2026-03-29.xml",
    }.get(params["documentType"])
    if name is None:
        name = (
            "solar_dst_start_2026-03-29.xml"
            if params["psrType"] == "B16"
            else "wind_onshore_dst_start_2026-03-29.xml"
        )
    return httpx.Response(200, content=(SYNTHETIC / name).read_bytes())


def test_ingest_entsoe_writes_each_series(monkeypatch: pytest.MonkeyPatch) -> None:
    written: dict[str, int] = {}

    def fake_write(
        _conn: Connection, series_id: str, points: Sequence[Point], retrieved_at: datetime
    ) -> WriteSummary:
        assert retrieved_at == NOW
        written[series_id] = len(points)
        return WriteSummary(len(points), 0, 0, 0)

    monkeypatch.setattr(pipeline, "write_revisable", fake_write)
    client = EntsoeClient(
        SecretStr("t"), transport=httpx.MockTransport(_entsoe_handler), sleep=lambda _s: None
    )
    inserted = pipeline.ingest_entsoe(_conn(), client, DAY, date(2026, 3, 30), NOW)
    assert set(inserted) == set(QUERIES)
    assert written[PRICE_SERIES] == 92
    assert sorted(written.values()) == [23, 23, 46, 92]


def test_failed_check_writes_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        content = (SYNTHETIC / "price_dst_start_2026-03-29.xml").read_text()
        # Make the price day too expensive for the clearing limits.
        return httpx.Response(200, content=content.replace(">55.0<", ">99999.0<"))

    def fail(*_args: object) -> WriteSummary:
        pytest.fail("nothing may be written after a failed check")

    monkeypatch.setattr(pipeline, "write_revisable", fail)
    client = EntsoeClient(
        SecretStr("t"), transport=httpx.MockTransport(handler), sleep=lambda _s: None
    )
    with pytest.raises(DataCheckError, match="outside the limits"):
        pipeline.ingest_entsoe(_conn(), client, DAY, date(2026, 3, 30), NOW)


def test_no_data_propagates() -> None:
    content = (SYNTHETIC / "no_data_acknowledgement.xml").read_bytes()
    client = EntsoeClient(
        SecretStr("t"),
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, content=content)),
        sleep=lambda _s: None,
    )
    with pytest.raises(NoDataError):
        pipeline.ingest_entsoe(_conn(), client, DAY, date(2026, 3, 30), NOW)


def _weather_client(handler: Any) -> OpenMeteoClient:
    return OpenMeteoClient(transport=httpx.MockTransport(handler), sleep=lambda _s: None)


def test_ingest_openmeteo_writes_each_run(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, datetime]] = []

    def fake_write(
        _conn: Connection,
        series_id: str,
        points: Sequence[Point],
        issued_at: datetime,
        _retrieved_at: datetime,
    ) -> int:
        calls.append((series_id, issued_at))
        return len(points)

    monkeypatch.setattr(pipeline, "write_issued", fake_write)
    body = (OPENMETEO / "ecmwf_ifs_run_2025-10-25T0000Z.json").read_bytes()
    client = _weather_client(lambda _r: httpx.Response(200, content=body))
    inserted = pipeline.ingest_openmeteo(
        _conn(), client, date(2025, 10, 25), date(2025, 10, 26), NOW
    )
    assert len(calls) == 24 * 6
    assert inserted["openmeteo.ecmwf_ifs.athens.temperature_2m"] == 72 * 6
    assert inserted["openmeteo.ecmwf_ifs.athens.shortwave_radiation"] == 71 * 6


def _not_available(_r: httpx.Request) -> httpx.Response:
    reason = "The requested model run is not available."
    return httpx.Response(400, content=json.dumps({"error": True, "reason": reason}))


def test_recent_unpublished_runs_are_skipped(caplog: pytest.LogCaptureFixture) -> None:
    client = _weather_client(_not_available)
    with caplog.at_level("WARNING"):
        inserted = pipeline.ingest_openmeteo(
            _conn(),
            client,
            date(2026, 12, 16),
            date(2026, 12, 17),
            datetime(2026, 12, 14, 8, tzinfo=UTC),
        )
    assert inserted == {}
    assert "not published yet" in caplog.text


def test_old_unavailable_run_is_an_error() -> None:
    client = _weather_client(_not_available)
    with pytest.raises(RunNotAvailableError):
        pipeline.ingest_openmeteo(_conn(), client, date(2025, 10, 25), date(2025, 10, 26), NOW)
