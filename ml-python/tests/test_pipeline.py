"""The ingest flow with the database writes replaced by recorders."""

from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager, nullcontext
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import cast

import pytest
import responses
from helpers import (
    ADMIE,
    OPENMETEO,
    admie_entry,
    admie_workbook,
    henex_file,
    mock_admie_day,
    mock_admie_files,
)
from pyrate_limiter import Duration, Rate
from test_henex import ARCHIVE_PAGE, _daily_page, _zip

from epp.ingest import admie, henex, openmeteo, pipeline, ratelimit
from epp.ingest.openmeteo import OpenMeteoClient, RunNotAvailableError, run_times
from epp.ingest.ratelimit import HostLimits, RateBudgetExhaustedError
from epp.ingest.web import LimitedSession, make_session
from epp.store.observations import Connection
from epp.timegrid import Point, Vintage

NOW = datetime(2026, 12, 14, 12, tzinfo=UTC)
VOLUME_SERIES = len(henex.SERIES_IDS)


# Just after the files of 2026-03-30 are overdue.
SOON = datetime(2026, 3, 31, 12, tzinfo=UTC)


def _fixed_clock(moment: datetime = NOW) -> Callable[[], datetime]:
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
    """Counts the transactions it was asked to open."""

    def __init__(self) -> None:
        self.transactions = 0

    def transaction(self) -> AbstractContextManager[None]:
        self.transactions += 1
        return nullcontext()


@pytest.fixture(autouse=True)
def _nothing_stored(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pipeline, "stored_versions", lambda _conn, _series: set())
    monkeypatch.setattr(pipeline, "stored_runs", lambda _conn, _series: set())


def _conn(fake: FakeConn | None = None) -> Connection:
    return cast("Connection", fake or FakeConn())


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
@pytest.mark.usefixtures("forecasts_only")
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
@pytest.mark.usefixtures("forecasts_only")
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
@pytest.mark.usefixtures("forecasts_only")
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


def _henex_with_one_day(tmp_path: Path) -> tuple[Connection, LimitedSession, date, date, Path]:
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
    assert len(writes.calls) == VOLUME_SERIES


@responses.activate
@pytest.mark.usefixtures("forecasts_only")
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
        assert inserted == dict.fromkeys(henex.SERIES_IDS, 25)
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


def _henex_with_a_mislabelled_file(
    tmp_path: Path,
) -> tuple[Connection, LimitedSession, date, date, Path]:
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
    assert inserted == dict.fromkeys(henex.SERIES_IDS, 25)
    assert len(writes.calls) == VOLUME_SERIES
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
    assert len(writes.calls) == VOLUME_SERIES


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
@pytest.mark.usefixtures("forecasts_only")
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
@pytest.mark.usefixtures("forecasts_only")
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
@pytest.mark.usefixtures("forecasts_only")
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
@pytest.mark.usefixtures("forecasts_only")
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


REQUIREMENTS = "ISP1Requirements"
AVAILABILITY = "ISP1UnitAvailabilities"
LOAD_FORECAST = "ISP1DayAheadLoadForecast"
REQUIREMENTS_DAY = date(2025, 10, 1)
REQUIREMENT_SERIES = admie.CATEGORIES[REQUIREMENTS].series_ids
BEFORE_GATE = "30.09.2025 12:59"
AT_GATE = "30.09.2025 13:00"
AFTER_GATE = "30.09.2025 13:25"


def _only(monkeypatch: pytest.MonkeyPatch, *names: str) -> None:
    monkeypatch.setattr(admie, "CATEGORIES", {n: admie.CATEGORIES[n] for n in names})


def _requirements_file() -> bytes:
    return (ADMIE / "20251001_ISP1Requirements_01.xlsx").read_bytes()


def _versions(category: str, *published: str) -> list[dict[str, str]]:
    return [
        admie_entry(category, REQUIREMENTS_DAY, upload, when)
        for upload, when in enumerate(published, start=1)
    ]


def _downloaded(category: str) -> list[str]:
    urls = [call.request.url for call in responses.calls if category in str(call.request.url)]
    return sorted(str(url).rsplit("_", 1)[1] for url in urls if str(url).endswith(".xlsx"))


@responses.activate
def test_versions_at_or_after_the_gate_are_only_downloaded_for_load_and_res(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    writes = Writes()
    monkeypatch.setattr(pipeline, "write_issued", writes)
    _only(monkeypatch, REQUIREMENTS, LOAD_FORECAST)
    published = ["30.09.2025 09:35", BEFORE_GATE, AT_GATE, AFTER_GATE]
    mock_admie_files(
        responses.mock, REQUIREMENTS, _versions(REQUIREMENTS, *published), _requirements_file()
    )
    load = (ADMIE / "20251001_ISP1DayAheadLoadForecast_02.xlsx").read_bytes()
    mock_admie_files(responses.mock, LOAD_FORECAST, _versions(LOAD_FORECAST, *published), load)
    inserted = pipeline.ingest_admie(
        _conn(), make_session(), REQUIREMENTS_DAY, date(2025, 10, 2), _fixed_clock()
    )
    assert _downloaded(REQUIREMENTS) == ["01.xlsx", "02.xlsx"]
    assert _downloaded(LOAD_FORECAST) == ["01.xlsx", "02.xlsx", "03.xlsx", "04.xlsx"]
    assert {sid: inserted[sid] for sid in REQUIREMENT_SERIES} == dict.fromkeys(
        REQUIREMENT_SERIES, 2 * 96
    )
    assert inserted["admie.load_forecast"] == 4 * 96
    issued = {call[2] for call in writes.calls if call[0] == "admie.reserve_up"}
    assert issued == {
        datetime(2025, 9, 30, 6, 35, tzinfo=UTC),  # 09:35 EEST
        datetime(2025, 9, 30, 9, 59, tzinfo=UTC),  # 12:59 EEST, a minute before the closure
    }


@responses.activate
def test_a_day_whose_versions_all_came_after_the_gate_is_not_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    writes = Writes()
    monkeypatch.setattr(pipeline, "write_issued", writes)
    _only(monkeypatch, REQUIREMENTS)
    mock_admie_files(
        responses.mock, REQUIREMENTS, _versions(REQUIREMENTS, AFTER_GATE), _requirements_file()
    )
    # The day is overdue (so a day with no file at all would fail) but not older than 7 days.
    now = _fixed_clock(datetime(2025, 10, 2, 12, tzinfo=UTC))
    inserted = pipeline.ingest_admie(
        _conn(), make_session(), REQUIREMENTS_DAY, date(2025, 10, 2), now
    )
    assert inserted == dict.fromkeys(REQUIREMENT_SERIES, 0)
    assert writes.calls == []
    assert len(responses.calls) == 1  # the listing only


@responses.activate
def test_a_day_with_no_listed_file_is_still_missing_for_the_new_categories(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(pipeline, "write_issued", Writes())
    _only(monkeypatch, REQUIREMENTS)
    mock_admie_files(responses.mock, REQUIREMENTS, [], b"")
    now = _fixed_clock(datetime(2025, 10, 2, 12, tzinfo=UTC))
    with pytest.raises(pipeline.MissingDataError, match="ISP1Requirements: no file for 1 days"):
        pipeline.ingest_admie(_conn(), make_session(), REQUIREMENTS_DAY, date(2025, 10, 2), now)


@responses.activate
def test_all_series_of_a_file_are_written_in_one_transaction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    writes = Writes()
    monkeypatch.setattr(pipeline, "write_issued", writes)
    _only(monkeypatch, REQUIREMENTS)
    mock_admie_files(
        responses.mock, REQUIREMENTS, _versions(REQUIREMENTS, BEFORE_GATE), _requirements_file()
    )
    conn = FakeConn()
    pipeline.ingest_admie(
        _conn(conn),
        make_session(),
        REQUIREMENTS_DAY,
        date(2025, 10, 2),
        _fixed_clock(),
    )
    assert conn.transactions == 1
    assert [call[0] for call in writes.calls] == list(REQUIREMENT_SERIES)


@responses.activate
def test_a_file_with_one_bad_series_writes_nothing(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def fail(*_args: object) -> int:
        pytest.fail("nothing of a file with a bad series may be written")

    def parse(raw: bytes, item: admie.ListedFile) -> dict[str, Vintage]:
        vintages = admie.parse_requirements(raw, item)
        down = vintages["admie.reserve_down"]
        vintages["admie.reserve_down"] = Vintage(down.day, down.issued_at, down.points[:-1])
        return vintages

    monkeypatch.setattr(pipeline, "write_issued", fail)
    category = admie.Category(REQUIREMENT_SERIES, parse, before_gate=True)
    monkeypatch.setattr(admie, "CATEGORIES", {REQUIREMENTS: category})
    mock_admie_files(
        responses.mock, REQUIREMENTS, _versions(REQUIREMENTS, BEFORE_GATE), _requirements_file()
    )
    now = _fixed_clock(datetime(2025, 10, 2, 12, tzinfo=UTC))
    with pytest.raises(pipeline.MissingDataError, match=r"ISP1Requirements: 1 bad files"):
        pipeline.ingest_admie(_conn(), make_session(), REQUIREMENTS_DAY, date(2025, 10, 2), now)
    assert "admie.reserve_down" in caplog.text


@responses.activate
def test_a_bad_price_writes_none_of_the_volumes_of_the_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def fail(*_args: object) -> int:
        pytest.fail("nothing of a file with a bad series may be written")

    monkeypatch.setattr(pipeline, "write_issued", fail)
    from helpers import henex_workbook  # noqa: PLC0415

    # The volumes of this file are fine, its price is outside the SDAC limits.
    raw = henex_workbook([("LOAD", hour, 99999.0) for hour in range(24)])
    archive = _zip({"Results/DAM/20250930_EL-DAM_Results_EN_v01.xlsx": raw})
    responses.get(henex.ARCHIVE_PAGE, body=ARCHIVE_PAGE.replace("2024_", "2025_"))
    responses.get(f"{henex.BASE_URL}/el/c/document_library/get_file", body=archive)
    now = _fixed_clock(datetime(2025, 10, 1, 12, tzinfo=UTC))
    with pytest.raises(pipeline.MissingDataError, match="1 bad files"):
        pipeline.ingest_henex(
            _conn(), make_session(), date(2025, 9, 30), date(2025, 10, 1), tmp_path, now=now
        )


@responses.activate
def test_all_series_of_a_henex_file_are_written_in_one_transaction(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(pipeline, "write_issued", Writes())
    conn = FakeConn()
    args = _henex_with_one_day(tmp_path)
    pipeline.ingest_henex(_conn(conn), *args[1:], now=_fixed_clock())
    assert conn.transactions == 1


@responses.activate
def test_a_rerun_downloads_and_inserts_nothing_for_the_new_categories(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    writes = Writes()
    monkeypatch.setattr(pipeline, "write_issued", writes)
    _only(monkeypatch, REQUIREMENTS)
    mock_admie_files(
        responses.mock, REQUIREMENTS, _versions(REQUIREMENTS, BEFORE_GATE), _requirements_file()
    )
    args = (_conn(), make_session(), REQUIREMENTS_DAY, date(2025, 10, 2))
    first = pipeline.ingest_admie(*args, now=_fixed_clock())
    assert first == dict.fromkeys(REQUIREMENT_SERIES, 96)
    stored = {(REQUIREMENTS_DAY, issued) for _s, _n, issued, _r in writes.calls}
    downloads = len(responses.calls)
    monkeypatch.setattr(pipeline, "stored_versions", lambda _conn, _series: stored)
    writes.calls.clear()
    again = pipeline.ingest_admie(*args, now=_fixed_clock())
    assert again == dict.fromkeys(REQUIREMENT_SERIES, 0)
    assert writes.calls == []
    assert len(responses.calls) - downloads == 1  # the listing, no file


@responses.activate
def test_a_series_added_to_a_loaded_category_fetches_the_stored_files_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    writes = Writes()
    monkeypatch.setattr(pipeline, "write_issued", writes)
    _only(monkeypatch, REQUIREMENTS)
    mock_admie_files(
        responses.mock, REQUIREMENTS, _versions(REQUIREMENTS, BEFORE_GATE), _requirements_file()
    )
    issued = datetime(2025, 9, 30, 9, 59, tzinfo=UTC)
    new_series = {"admie.res_forecast_isp", "admie.load_forecast_isp"}
    # The file is stored with the four series from before the two were added.
    stored = {
        series: set() if series in new_series else {(REQUIREMENTS_DAY, issued)}
        for series in REQUIREMENT_SERIES
    }
    monkeypatch.setattr(
        pipeline,
        "stored_versions",
        lambda _conn, ids: set().union(*(stored[series] for series in ids)),
    )
    assert REQUIREMENT_SERIES[0] in new_series
    pipeline.ingest_admie(
        _conn(), make_session(), REQUIREMENTS_DAY, date(2025, 10, 2), now=_fixed_clock()
    )
    assert _downloaded(REQUIREMENTS) == ["01.xlsx"]
    assert {call[0] for call in writes.calls} == set(REQUIREMENT_SERIES)


@responses.activate
def test_availability_is_one_daily_row_per_fuel_and_unit(monkeypatch: pytest.MonkeyPatch) -> None:
    writes = Writes()
    monkeypatch.setattr(pipeline, "write_issued", writes)
    _only(monkeypatch, AVAILABILITY)
    day = date(2026, 12, 9)
    raw = (ADMIE / "20261209_ISP1UnitAvailabilities_01.xlsx").read_bytes()
    entry = admie_entry(AVAILABILITY, day, 1, "08.12.2026 09:35")
    mock_admie_files(responses.mock, AVAILABILITY, [entry], raw)
    inserted = pipeline.ingest_admie(
        _conn(), make_session(), day, date(2026, 12, 10), _fixed_clock()
    )
    # The file lists 38 units; the others have no row.
    written = [call[0] for call in writes.calls]
    assert written[:3] == list(admie.CATEGORIES[AVAILABILITY].series_ids[:3])
    assert len(written) == len(set(written)) == 3 + 38
    assert {call[1] for call in writes.calls} == {1}
    assert inserted == {
        series: int(series in written) for series in admie.CATEGORIES[AVAILABILITY].series_ids
    }
