"""The ingest flow with the database writes replaced by recorders."""

from collections.abc import Sequence
from contextlib import nullcontext
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import responses
from helpers import OPENMETEO, admie_workbook, henex_file, mock_admie_day
from pyrate_limiter import Duration, Rate
from test_henex import ARCHIVE_PAGE, _daily_page, _zip

from epp.ingest import admie, henex, openmeteo, pipeline, ratelimit
from epp.ingest.openmeteo import OpenMeteoClient, RunNotAvailableError, run_times
from epp.ingest.ratelimit import HostLimits, RateBudgetExhaustedError
from epp.ingest.web import make_session
from epp.store.observations import Connection
from epp.timegrid import Point

NOW = datetime(2026, 12, 14, 12, tzinfo=UTC)


# Just after the files of 2026-03-30 are overdue.
SOON = datetime(2026, 3, 31, 12, tzinfo=UTC)


def _fixed_clock(moment: datetime = NOW) -> Any:
    return lambda: moment


class SteppingClock:
    """A clock that moves one minute on every call and records the calls in ``events``."""

    def __init__(self, events: list[str]) -> None:
        self.events = events
        self.calls = 0

    def __call__(self) -> datetime:
        self.calls += 1
        self.events.append("now")
        return NOW + timedelta(minutes=self.calls)


class FakeConn:
    def transaction(self) -> Any:
        return nullcontext()


@pytest.fixture(autouse=True)
def _nothing_stored(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pipeline, "stored_versions", lambda _conn, _series: set())
    monkeypatch.setattr(pipeline, "stored_runs", lambda _conn, _series: set())


def _conn() -> Connection:
    return FakeConn()  # type: ignore[return-value]


class Writes:
    """Records the calls of ``write_issued``."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, int, datetime, datetime]] = []

    def __call__(
        self,
        _conn: Connection,
        series_id: str,
        points: Sequence[Point],
        issued_at: datetime,
        retrieved_at: datetime,
    ) -> int:
        self.calls.append((series_id, len(points), issued_at, retrieved_at))
        return len(points)


@responses.activate
def test_ingest_admie_writes_each_version_of_each_series(monkeypatch: pytest.MonkeyPatch) -> None:
    writes = Writes()
    monkeypatch.setattr(pipeline, "write_issued", writes)
    mock_admie_day(responses.mock, "20260329")
    inserted = pipeline.ingest_admie(
        _conn(), make_session(), date(2026, 3, 29), date(2026, 3, 30), _fixed_clock()
    )
    assert inserted == {"admie.load_forecast": 184, "admie.res_forecast": 184}
    assert sorted((series, points) for series, points, _i, _r in writes.calls) == [
        ("admie.load_forecast", 92),
        ("admie.load_forecast", 92),
        ("admie.res_forecast", 92),
        ("admie.res_forecast", 92),
    ]
    issued = sorted(
        issued for series, _p, issued, _r in writes.calls if series.endswith("load_forecast")
    )
    # 09:25 and 13:25 Athens time (UTC+2) on D-1.
    assert issued == [
        datetime(2026, 3, 28, 7, 25, tzinfo=UTC),
        datetime(2026, 3, 28, 11, 25, tzinfo=UTC),
    ]


@responses.activate
def test_overdue_days_without_a_file_are_an_error_after_both_categories(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    writes = Writes()
    monkeypatch.setattr(pipeline, "write_issued", writes)
    mock_admie_day(responses.mock, "20260329")
    with pytest.raises(pipeline.MissingDataError) as excinfo:
        pipeline.ingest_admie(
            _conn(), make_session(), date(2026, 3, 29), date(2026, 3, 31), _fixed_clock(SOON)
        )
    assert "admie.load_forecast: no file for 1 days, first 2026-03-30" in str(excinfo.value)
    assert "admie.res_forecast: no file for 1 days, first 2026-03-30" in str(excinfo.value)
    assert len(writes.calls) == 4  # the files of the day that exists were written


@responses.activate
def test_days_not_yet_due_without_a_file_are_a_warning(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(pipeline, "write_issued", Writes())
    mock_admie_day(responses.mock, "20260329")
    early = datetime(2026, 3, 29, 12, tzinfo=UTC)  # 2026-03-30 starts at 22:00Z the day before
    with caplog.at_level("WARNING"):
        pipeline.ingest_admie(
            _conn(), make_session(), date(2026, 3, 29), date(2026, 3, 31), _fixed_clock(early)
        )
    assert "no file for 2026-03-30 yet, skipped" in caplog.text


def _henex_with_one_day(tmp_path: Path) -> tuple[Any, ...]:
    archive = _zip({"Results/DAM/20241027_EL-DAM_Results_EN_v01.xlsx": henex_file("20241027")})
    responses.get(henex.ARCHIVE_PAGE, body=ARCHIVE_PAGE)
    responses.get(f"{henex.BASE_URL}/el/c/document_library/get_file", body=archive)
    responses.get(henex.DAILY_PAGE, body=_daily_page(["20261213"]))
    return (_conn(), make_session(), date(2024, 10, 27), date(2024, 10, 29), tmp_path)


@responses.activate
def test_henex_overdue_days_without_a_file_are_an_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    writes = Writes()
    monkeypatch.setattr(pipeline, "write_issued", writes)
    with pytest.raises(pipeline.MissingDataError, match="no file for 1 days, first 2024-10-28"):
        pipeline.ingest_henex(
            *_henex_with_one_day(tmp_path), now=_fixed_clock(datetime(2024, 10, 30, tzinfo=UTC))
        )
    assert len(writes.calls) == 1


@responses.activate
def test_old_source_gaps_are_a_warning_not_an_error(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(pipeline, "write_issued", Writes())
    mock_admie_day(responses.mock, "20260329")
    late = SOON + pipeline.GAP_ERROR_WINDOW + timedelta(days=1)
    with caplog.at_level("WARNING"):
        pipeline.ingest_admie(
            _conn(), make_session(), date(2026, 3, 29), date(2026, 3, 31), _fixed_clock(late)
        )
    assert "the source has no file for 2026-03-30" in caplog.text


@responses.activate
def test_henex_days_not_yet_due_are_a_warning(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(pipeline, "write_issued", Writes())
    early = datetime(2024, 10, 27, 12, tzinfo=UTC)
    with caplog.at_level("WARNING"):
        pipeline.ingest_henex(*_henex_with_one_day(tmp_path), now=_fixed_clock(early))
    assert "no file for 2024-10-28 yet, skipped" in caplog.text


@responses.activate
def test_ingest_henex_uses_the_cached_archive(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    writes = Writes()
    monkeypatch.setattr(pipeline, "write_issued", writes)
    raw = henex_file("20241027")
    archive = _zip({"Results/DAM/20241027_EL-DAM_Results_EN_v01.xlsx": raw})
    responses.get(henex.ARCHIVE_PAGE, body=ARCHIVE_PAGE)
    zip_call = responses.get(f"{henex.BASE_URL}/el/c/document_library/get_file", body=archive)
    for _ in range(2):
        inserted = pipeline.ingest_henex(
            _conn(),
            make_session(),
            date(2024, 10, 27),
            date(2024, 10, 28),
            tmp_path,
            now=_fixed_clock(),
        )
        assert inserted == {henex.SERIES_ID: 25}
    assert zip_call.call_count == 1
    assert writes.calls[0] == (
        henex.SERIES_ID,
        25,
        datetime(2024, 10, 26, 12, 21, 7, tzinfo=UTC),
        NOW,
    )


@responses.activate
def test_a_recent_failed_check_writes_nothing_and_fails_the_run(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def fail(*_args: object) -> int:
        pytest.fail("nothing may be written after a failed check")

    monkeypatch.setattr(pipeline, "write_issued", fail)
    # An hourly file whose last hour is missing: a gap at the end of the day.
    from helpers import henex_workbook  # noqa: PLC0415

    raw = henex_workbook([("LOAD", hour, 50.0) for hour in range(23)])
    archive = _zip({"Results/DAM/20250930_EL-DAM_Results_EN_v01.xlsx": raw})
    responses.get(henex.ARCHIVE_PAGE, body=ARCHIVE_PAGE.replace("2024_", "2025_"))
    responses.get(f"{henex.BASE_URL}/el/c/document_library/get_file", body=archive)
    now = _fixed_clock(datetime(2025, 10, 1, 12, tzinfo=UTC))
    with pytest.raises(pipeline.MissingDataError, match=r"1 bad files, first 20250930_EL-DAM"):
        pipeline.ingest_henex(
            _conn(), make_session(), date(2025, 9, 30), date(2025, 10, 1), tmp_path, now=now
        )


def _henex_with_a_mislabelled_file(tmp_path: Path) -> tuple[Any, ...]:
    """The archive holds the file of 2024-10-27 and, under the name of 2024-10-26, the same."""
    raw = henex_file("20241027")
    archive = _zip(
        {
            "Results/DAM/20241026_EL-DAM_Results_EN_v01.xlsx": raw,
            "Results/DAM/20241027_EL-DAM_Results_EN_v01.xlsx": raw,
        }
    )
    responses.get(henex.ARCHIVE_PAGE, body=ARCHIVE_PAGE)
    responses.get(f"{henex.BASE_URL}/el/c/document_library/get_file", body=archive)
    return (_conn(), make_session(), date(2024, 10, 26), date(2024, 10, 28), tmp_path)


@responses.activate
def test_henex_old_bad_file_is_skipped_with_a_warning(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    writes = Writes()
    monkeypatch.setattr(pipeline, "write_issued", writes)
    with caplog.at_level("INFO"):
        inserted = pipeline.ingest_henex(
            *_henex_with_a_mislabelled_file(tmp_path), now=_fixed_clock()
        )
    assert inserted == {henex.SERIES_ID: 25}
    assert len(writes.calls) == 1
    assert "skipped the bad old file 20241026_EL-DAM_Results_EN_v01.xlsx" in caplog.text
    assert "1 bad files skipped" in caplog.text


@responses.activate
def test_henex_recent_bad_file_fails_the_run_after_the_others_are_written(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    writes = Writes()
    monkeypatch.setattr(pipeline, "write_issued", writes)
    now = _fixed_clock(datetime(2024, 10, 28, 12, tzinfo=UTC))
    with pytest.raises(pipeline.MissingDataError, match=r"1 bad files, first 20241026_EL-DAM"):
        pipeline.ingest_henex(*_henex_with_a_mislabelled_file(tmp_path), now=now)
    assert len(writes.calls) == 1


ADMIE_FILES = [
    # (name, day it is listed for, day it holds)
    ("20251103_ISP1DayAheadLoadForecast_01.xlsx", date(2025, 11, 3), date(2025, 11, 3)),
    ("20251104_ISP1DayAheadLoadForecast_01.xlsx", date(2025, 11, 4), date(2025, 11, 3)),
]


def _admie_with_a_mislabelled_file() -> None:
    listing = []
    for name, listed, held in ADMIE_FILES:
        url = f"https://www.admie.gr/files/{name}"
        listing.append(
            {
                "file_path": url,
                "file_fromdate": listed.strftime("%d.%m.%Y"),
                "file_published": (listed - timedelta(days=1)).strftime("%d.%m.%Y") + " 09:25",
            }
        )
        responses.get(url, body=admie_workbook(held))
    responses.get(admie.LIST_URL, json=listing)


@responses.activate
def test_admie_old_bad_file_is_skipped_and_the_rest_written(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    writes = Writes()
    monkeypatch.setattr(pipeline, "write_issued", writes)
    _admie_with_a_mislabelled_file()
    with caplog.at_level("WARNING"):
        pipeline.ingest_admie(
            _conn(), make_session(), date(2025, 11, 3), date(2025, 11, 5), _fixed_clock()
        )
    # One good file for each of the two categories, which are served the same listing.
    assert [series for series, *_rest in writes.calls] == [
        "admie.load_forecast",
        "admie.res_forecast",
    ]
    assert "skipped the bad old file 20251104_ISP1DayAheadLoadForecast_01.xlsx" in caplog.text
    assert "the file holds the day 2025-11-03, not 2025-11-04" in caplog.text


@responses.activate
def test_admie_recent_bad_file_fails_the_run_after_both_categories(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    writes = Writes()
    monkeypatch.setattr(pipeline, "write_issued", writes)
    _admie_with_a_mislabelled_file()
    now = _fixed_clock(datetime(2025, 11, 5, 12, tzinfo=UTC))
    with pytest.raises(pipeline.MissingDataError) as excinfo:
        pipeline.ingest_admie(_conn(), make_session(), date(2025, 11, 3), date(2025, 11, 5), now)
    assert "admie.load_forecast: 1 bad files, first 20251104_ISP1DayAheadLoadForecast_01" in str(
        excinfo.value
    )
    assert "admie.res_forecast: 1 bad files" in str(excinfo.value)
    assert len(writes.calls) == 2


@responses.activate
def test_an_exhausted_budget_stops_after_the_written_files(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """3 calls an hour: the listing and the two versions of the first category, then a stop."""
    monkeypatch.setattr(ratelimit, "HOST_RATES", {"www.admie.gr": [Rate(3, Duration.HOUR)]})
    writes = Writes()
    monkeypatch.setattr(pipeline, "write_issued", writes)
    mock_admie_day(responses.mock, "20260329")
    now_ms = int(NOW.timestamp() * 1000)
    limits = HostLimits(tmp_path / "limits.sqlite", clock=lambda: now_ms, pause=lambda _s: None)
    with (
        make_session(limits) as session,
        pytest.raises(RateBudgetExhaustedError, match=r"3 calls per 1:00:00.*free again at"),
    ):
        pipeline.ingest_admie(
            _conn(), session, date(2026, 3, 29), date(2026, 3, 30), _fixed_clock()
        )
    assert [series for series, *_rest in writes.calls] == ["admie.load_forecast"] * 2


def _weather_client() -> OpenMeteoClient:
    return OpenMeteoClient(make_session())


@responses.activate
def test_ingest_openmeteo_writes_each_run(monkeypatch: pytest.MonkeyPatch) -> None:
    writes = Writes()
    monkeypatch.setattr(pipeline, "write_issued", writes)
    responses.get(
        openmeteo.BASE_URL, body=(OPENMETEO / "ecmwf_ifs_run_2025-10-25T0000Z.json").read_bytes()
    )
    inserted = pipeline.ingest_openmeteo(
        _conn(), _weather_client(), date(2025, 10, 25), date(2025, 10, 26), _fixed_clock()
    )
    assert len(writes.calls) == 24 * 6
    assert inserted["openmeteo.ecmwf_ifs.athens.temperature_2m"] == 72 * 6
    assert inserted["openmeteo.ecmwf_ifs.athens.shortwave_radiation"] == 71 * 6


def _not_available() -> None:
    reason = "The requested model run is not available."
    responses.get(openmeteo.BASE_URL, status=400, json={"error": True, "reason": reason})


@responses.activate
def test_recent_unpublished_runs_are_skipped(caplog: pytest.LogCaptureFixture) -> None:
    _not_available()
    with caplog.at_level("WARNING"):
        inserted = pipeline.ingest_openmeteo(
            _conn(),
            _weather_client(),
            date(2026, 12, 16),
            date(2026, 12, 17),
            _fixed_clock(datetime(2026, 12, 14, 8, tzinfo=UTC)),
        )
    assert inserted == {}
    assert "not published yet" in caplog.text


@responses.activate
def test_old_unavailable_run_is_an_error() -> None:
    _not_available()
    with pytest.raises(RunNotAvailableError):
        pipeline.ingest_openmeteo(
            _conn(), _weather_client(), date(2025, 10, 25), date(2025, 10, 26), _fixed_clock()
        )


@responses.activate
def test_retrieved_at_is_taken_after_each_fetch(monkeypatch: pytest.MonkeyPatch) -> None:
    events: list[str] = []
    clock = SteppingClock(events)
    writes = Writes()
    monkeypatch.setattr(pipeline, "write_issued", writes)
    body = (OPENMETEO / "ecmwf_ifs_run_2025-10-25T0000Z.json").read_bytes()

    def fetch(_request: object) -> tuple[int, dict[str, str], bytes]:
        events.append("fetch")
        return 200, {}, body

    responses.add_callback(responses.GET, openmeteo.BASE_URL, callback=fetch)
    pipeline.ingest_openmeteo(
        _conn(), _weather_client(), date(2025, 10, 25), date(2025, 10, 26), clock
    )
    runs = run_times(date(2025, 10, 25), date(2025, 10, 26))
    assert events == ["fetch", "now"] * len(runs)
    for index, run in enumerate(runs, start=1):
        at = {r for _s, _p, i, r in writes.calls if i == run}
        assert at == {NOW + timedelta(minutes=index)}


@responses.activate
def test_ingest_admie_skips_versions_already_stored(monkeypatch: pytest.MonkeyPatch) -> None:
    writes = Writes()
    monkeypatch.setattr(pipeline, "write_issued", writes)
    mock_admie_day(responses.mock, "20260329")
    first = pipeline.ingest_admie(
        _conn(), make_session(), date(2026, 3, 29), date(2026, 3, 30), _fixed_clock()
    )
    stored = {(date(2026, 3, 29), call[2]) for call in writes.calls}
    downloads = len(responses.calls)
    monkeypatch.setattr(pipeline, "stored_versions", lambda _conn, _series: stored)
    again = pipeline.ingest_admie(
        _conn(), make_session(), date(2026, 3, 29), date(2026, 3, 30), _fixed_clock()
    )
    assert first == {"admie.load_forecast": 184, "admie.res_forecast": 184}
    assert again == {"admie.load_forecast": 0, "admie.res_forecast": 0}
    # The rerun only lists: one listing per category, no file downloads.
    assert len(responses.calls) - downloads == 2
