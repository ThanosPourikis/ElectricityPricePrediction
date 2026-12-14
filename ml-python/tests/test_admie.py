import re
from datetime import UTC, date, datetime, timedelta

import pytest
import requests
import responses
from helpers import ADMIE, REPO_ROOT, admie_listing, admie_workbook, mock_admie_day

from epp.ingest import admie
from epp.ingest.checks import DataCheckError, run_checks
from epp.ingest.web import FetchError, make_session
from epp.timegrid import Vintage

CATEGORY = "ISP1DayAheadLoadForecast"
ISSUED = datetime(2026, 1, 1, tzinfo=UTC)


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(admie, "sleep", lambda _seconds: None)


def _parse(name: str) -> Vintage:
    day = date(int(name[:4]), int(name[4:6]), int(name[6:8]))
    item = admie.ListedFile(f"https://example.invalid/{name}", day, ISSUED)
    return admie.parse_forecast((ADMIE / name).read_bytes(), item)


@pytest.mark.parametrize(
    ("name", "count", "minutes"),
    [
        ("20250930_ISP1DayAheadLoadForecast_01.xlsx", 48, 30),
        ("20250930_ISP1DayAheadRESForecast_03.xlsx", 48, 30),
        ("20251001_ISP1DayAheadLoadForecast_02.xlsx", 96, 15),
        ("20251001_ISP1DayAheadRESForecast_01.xlsx", 96, 15),
        ("20241027_ISP1DayAheadLoadForecast_02.xlsx", 50, 30),
        ("20251026_ISP1DayAheadRESForecast_02.xlsx", 100, 15),
        ("20260329_ISP1DayAheadLoadForecast_01.xlsx", 92, 15),
        ("20260329_ISP1DayAheadRESForecast_02.xlsx", 92, 15),
    ],
)
def test_recorded_files_cover_their_brussels_day(name: str, count: int, minutes: int) -> None:
    vintage = _parse(name)
    assert len(vintage.points) == count
    assert {p.resolution_minutes for p in vintage.points} == {minutes}
    run_checks("admie.load_forecast", vintage.points, vintage.day, vintage.day + timedelta(days=1))


def test_old_layout_values_follow_the_header_not_the_column() -> None:
    # The old layout has a blank spacer column between positions 34 and 35 (17:00 and 17:30).
    points = {p.ts_utc: p.value for p in _parse("20250930_ISP1DayAheadLoadForecast_01.xlsx").points}
    assert points[datetime(2025, 9, 29, 22, tzinfo=UTC)] == 4220.0
    assert points[datetime(2025, 9, 30, 21, 30, tzinfo=UTC)] == 4450.0


def test_new_layout_first_and_last_position() -> None:
    points = _parse("20251001_ISP1DayAheadLoadForecast_02.xlsx").points
    assert (points[0].ts_utc, points[0].value) == (datetime(2025, 9, 30, 22, tzinfo=UTC), 4240.0)
    assert (points[-1].ts_utc, points[-1].value) == (
        datetime(2025, 10, 1, 21, 45, tzinfo=UTC),
        4280.0,
    )


def test_spring_dst_drops_the_wall_clock_hour_that_does_not_exist() -> None:
    # 2026-03-29: positions 9 to 12 are 02:00 to 03:00 Brussels time. The file has values there,
    # but the hour does not exist, so position 13 (03:00 CEST = 01:00Z) follows 01:45 CET.
    points = {p.ts_utc: p.value for p in _parse("20260329_ISP1DayAheadLoadForecast_02.xlsx").points}
    assert points[datetime(2026, 3, 29, 0, 45, tzinfo=UTC)] == 4330.0  # position 8
    assert points[datetime(2026, 3, 29, 1, 0, tzinfo=UTC)] == 4190.0  # position 13
    assert len(points) == 92


def test_autumn_dst_stores_the_one_value_for_both_occurrences() -> None:
    # 2025-10-26: wall-clock 02:00 happens at 00:00Z and again at 01:00Z.
    points = {p.ts_utc: p.value for p in _parse("20251026_ISP1DayAheadRESForecast_01.xlsx").points}
    for quarter in range(4):
        first = datetime(2025, 10, 26, 0, 15 * quarter, tzinfo=UTC)
        assert points[first] == points[first + timedelta(hours=1)]


def test_day_in_the_file_must_match_the_listing() -> None:
    item = admie.ListedFile("https://example.invalid/x", date(2025, 10, 2), ISSUED)
    raw = (ADMIE / "20251001_ISP1DayAheadLoadForecast_02.xlsx").read_bytes()
    with pytest.raises(admie.AdmieError, match="holds the day 2025-10-01"):
        admie.parse_forecast(raw, item)


@responses.activate
def test_listing_converts_athens_publication_time_to_utc() -> None:
    mock_admie_day(responses.mock, "20251026")
    listed = admie.list_files(make_session(), CATEGORY, date(2025, 10, 26), date(2025, 10, 27))
    assert sorted(item.published for item in listed) == [
        datetime(2025, 10, 25, 6, 25, tzinfo=UTC),  # 09:25 EEST
        datetime(2025, 10, 25, 10, 25, tzinfo=UTC),  # 13:25 EEST
    ]
    assert {item.day for item in listed} == {date(2025, 10, 26)}
    assert len(admie_listing(CATEGORY, "20251026")) == 2


@responses.activate
def test_listing_sends_the_inclusive_last_day() -> None:
    mock_admie_day(responses.mock, "20251026")
    admie.list_files(make_session(), CATEGORY, date(2025, 10, 26), date(2025, 10, 27))
    query = responses.calls[0].request.params  # type: ignore[attr-defined]
    assert (query["dateStart"], query["dateEnd"]) == ("2025-10-26", "2025-10-26")


@responses.activate
def test_html_answer_is_retried_then_succeeds(caplog: pytest.LogCaptureFixture) -> None:
    listing = admie_listing(CATEGORY, "20251026")
    responses.get(admie.LIST_URL, body="<html>busy</html>", content_type="text/html")
    responses.get(admie.LIST_URL, body="<html>busy</html>", content_type="text/html")
    responses.get(admie.LIST_URL, json=listing)
    with caplog.at_level("WARNING"):
        listed = admie.list_files(make_session(), CATEGORY, date(2025, 10, 26), date(2025, 10, 27))
    assert len(listed) == 2
    assert caplog.text.count("without JSON") == 2


@responses.activate
def test_html_answer_every_time_fails_clearly() -> None:
    responses.get(admie.LIST_URL, body="<html>busy</html>", content_type="text/html")
    with pytest.raises(admie.AdmieError, match=r"5 times without JSON"):
        admie.list_files(make_session(), CATEGORY, date(2025, 10, 26), date(2025, 10, 27))
    assert len(responses.calls) == admie.LISTING_ATTEMPTS


@responses.activate
def test_long_ranges_are_split_into_chunks() -> None:
    responses.get(admie.LIST_URL, json=[])
    admie.list_files(make_session(), CATEGORY, date(2023, 1, 1), date(2024, 12, 31))
    starts = [call.request.params["dateStart"] for call in responses.calls]  # type: ignore[attr-defined]
    assert starts == ["2023-01-01", "2024-01-01"]


@responses.activate
def test_entries_outside_the_range_are_dropped() -> None:
    responses.get(admie.LIST_URL, json=admie_listing(CATEGORY, "20251026"))
    assert admie.list_files(make_session(), CATEGORY, date(2025, 10, 27), date(2025, 10, 28)) == []


@responses.activate
def test_unexpected_listing_entry_is_an_error() -> None:
    responses.get(admie.LIST_URL, json=[{"file_path": "x"}])
    with pytest.raises(admie.AdmieError, match="unexpected"):
        admie.list_files(make_session(), CATEGORY, date(2025, 10, 26), date(2025, 10, 27))


@responses.activate
def test_blocked_download_is_an_error() -> None:
    url = "https://www.admie.gr/x/20251026_ISP1DayAheadLoadForecast_01.xlsx"
    responses.get(url, status=403, body="<html>Web Page Blocked</html>")
    item = admie.ListedFile(url, date(2025, 10, 26), ISSUED)
    with pytest.raises(FetchError, match="403"):
        list(admie.fetch_files(make_session(), [item]))


@responses.activate
def test_connection_error_is_a_fetch_error() -> None:
    responses.get(admie.LIST_URL, body=requests.ConnectionError("down"))
    with pytest.raises(FetchError, match="down"):
        admie.list_files(make_session(), CATEGORY, date(2025, 10, 26), date(2025, 10, 27))


def test_series_ids_match_the_migration() -> None:
    sql = (REPO_ROOT / "db" / "migrations" / "20261214000000_observations.sql").read_text()
    in_sql = set(re.findall(r"\('((?:admie|henex)\.[a-z_]+)'", sql))
    assert in_sql == {*admie.CATEGORIES.values(), "henex.day_ahead_price"}


@responses.activate
def test_uploads_published_in_the_same_minute_keep_only_the_last() -> None:
    base = "https://www.admie.gr/x/20220604_ISP1DayAheadLoadForecast_"

    def entry(upload: int, published: str) -> dict[str, str]:
        return {
            "file_path": f"{base}{upload:02d}.xlsx",
            "file_fromdate": "04.06.2022",
            "file_published": published,
        }

    listing = [
        entry(20, "03.06.2022 23:35"),
        entry(19, "03.06.2022 23:35"),
        entry(18, "03.06.2022 13:20"),
    ]
    responses.get(admie.LIST_URL, json=listing)
    listed = admie.list_files(make_session(), CATEGORY, date(2022, 6, 4), date(2022, 6, 5))
    assert [f.url[-8:] for f in listed] == ["_20.xlsx", "_18.xlsx"]


def test_a_blank_position_is_a_gap_in_the_coverage_check() -> None:
    day = date(2025, 10, 2)
    item = admie.ListedFile("https://example.invalid/x", day, ISSUED)
    whole = admie.parse_forecast(admie_workbook(day), item)
    run_checks("admie.load_forecast", whole.points, day, day + timedelta(days=1))
    assert len(whole.points) == 96
    holed = admie.parse_forecast(admie_workbook(day, missing=40), item)
    assert len(holed.points) == 95
    with pytest.raises(DataCheckError, match="gap"):
        run_checks("admie.load_forecast", holed.points, day, day + timedelta(days=1))


@pytest.mark.parametrize(
    "raw",
    [
        b"not an excel file",
        (ADMIE / "20251001_ISP1DayAheadLoadForecast_01.xlsx").read_bytes()[:3000],
    ],
)
def test_unreadable_files_are_admie_errors(raw: bytes) -> None:
    item = admie.ListedFile("https://example.invalid/x", date(2025, 10, 1), ISSUED)
    with pytest.raises(admie.AdmieError, match=r"https://example\.invalid/x"):
        admie.parse_forecast(raw, item)
