import re
import zipfile
from datetime import UTC, date, datetime, timedelta
from io import BytesIO
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest
import responses
from helpers import henex_file, henex_workbook
from requests import PreparedRequest

from epp.ingest import henex
from epp.ingest.checks import run_checks
from epp.ingest.web import FetchError, make_session
from epp.timegrid import MARKET_TZ, day_bounds

_GET = "/el/c/document_library/get_file?groupId=1&uuid="
ARCHIVE_PAGE = (
    f'<a href="{_GET}aaa">2024_EL-DAM-IDAs-CRIDAs_Results</a>'
    f'<a href="{_GET}bbb">2024_EL-DAM-IDAs-CRIDAs_PrelimResults</a>'
    f'<a href="{_GET}ccc">2021_EL-DAM-CRIDAs_LIDAs_Results</a>'
)


NAME = "20250930_EL-DAM_Results_EN_v01.xlsx"


def _name(day: str) -> str:
    return f"{day}_EL-DAM_Results_EN_v01.xlsx"


def _zip(members: dict[str, bytes]) -> bytes:
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, content in members.items():
            archive.writestr(name, content)
    return buffer.getvalue()


@pytest.mark.parametrize(
    ("day", "count", "minutes", "issued_at"),
    [
        ("20250930", 24, 60, datetime(2025, 9, 29, 12, 21, 7, tzinfo=UTC)),
        ("20251001", 96, 15, datetime(2025, 9, 30, 12, 23, 36, tzinfo=UTC)),
        ("20241027", 25, 60, datetime(2024, 10, 26, 12, 21, 7, tzinfo=UTC)),
        ("20251026", 100, 15, datetime(2025, 10, 25, 12, 15, 8, tzinfo=UTC)),
        ("20260329", 92, 15, datetime(2026, 3, 28, 13, 15, 9, tzinfo=UTC)),
    ],
)
def test_recorded_files_cover_their_brussels_day(
    day: str, count: int, minutes: int, issued_at: datetime
) -> None:
    vintage = henex.parse_results(henex_file(day), _name(day))
    assert vintage.day == date.fromisoformat(day)
    assert vintage.issued_at == issued_at
    assert len(vintage.points) == count
    assert {p.resolution_minutes for p in vintage.points} == {minutes}
    start, _end = day_bounds(vintage.day, MARKET_TZ)
    assert vintage.points[0].ts_utc == start
    run_checks(henex.SERIES_ID, vintage.points, vintage.day, vintage.day + timedelta(days=1))


def test_repeated_autumn_hour_keeps_both_prices_in_order() -> None:
    # 2024-10-27: the label 02:00 appears twice, 02:00 CEST (00:00Z) and 02:00 CET (01:00Z).
    points = {
        p.ts_utc: p.value
        for p in henex.parse_results(henex_file("20241027"), _name("20241027")).points
    }
    assert points[datetime(2024, 10, 27, 0, tzinfo=UTC)] == 82.23
    assert points[datetime(2024, 10, 27, 1, tzinfo=UTC)] == 80.43


def test_price_is_the_domestic_price_when_border_rows_differ() -> None:
    raw = henex_workbook(
        [("LOAD", 0, 50.0), ("SUPPLY", 0, 50.0), ("GR-IT", 0, 77.0), ("LOAD", 1, 60.0)]
    )
    assert [p.value for p in henex.parse_results(raw, NAME).points] == [50.0, 60.0]


def test_disagreeing_domestic_rows_are_an_error() -> None:
    raw = henex_workbook([("LOAD", 0, 50.0), ("SUPPLY", 0, 51.0)])
    with pytest.raises(henex.HenexError, match="disagree"):
        henex.parse_results(raw, NAME)


def test_file_without_domestic_rows_is_an_error() -> None:
    with pytest.raises(henex.HenexError, match="domestic"):
        henex.parse_results(henex_workbook([("GR-IT", 0, 50.0)]), NAME)


def test_no_workbook_warning_leaks() -> None:
    # pyproject turns warnings into errors, so this fails if the openpyxl warning is not silenced.
    henex.parse_results(henex_file("20250930"), NAME)


@responses.activate
def test_archive_zip_is_downloaded_once_and_cached(tmp_path: Path) -> None:
    raw = henex_file("20241027")
    archive = _zip({"Results/DAM/20241027_EL-DAM_Results_EN_v01.xlsx": raw, "Results/x.txt": b"x"})
    responses.get(henex.ARCHIVE_PAGE, body=ARCHIVE_PAGE)
    zip_url = responses.get(f"{henex.BASE_URL}/el/c/document_library/get_file", body=archive)
    session = make_session()
    for _ in range(2):
        files = list(henex.fetch_results(session, date(2024, 10, 27), date(2024, 10, 28), tmp_path))
        assert files == [("20241027_EL-DAM_Results_EN_v01.xlsx", raw)]
    assert zip_url.call_count == 1
    assert (tmp_path / "henex" / "2024_EL-DAM-IDAs-CRIDAs_Results.zip").exists()


@responses.activate
def test_nested_archive_of_2021(tmp_path: Path) -> None:
    raw = henex_file("20250930")
    inner = _zip({"2021_EL-DAM_Results/20210615_EL-DAM_Results_EN_v01.xlsx": raw})
    outer = _zip({"2021_EL-DAM_Results.zip": inner, "2021_EL-LIDA1-CRIDA1_Results.zip": b"no"})
    responses.get(henex.ARCHIVE_PAGE, body=ARCHIVE_PAGE)
    responses.get(f"{henex.BASE_URL}/el/c/document_library/get_file", body=outer)
    session = make_session()
    files = list(henex.fetch_results(session, date(2021, 6, 15), date(2021, 6, 16), tmp_path))
    assert [name for name, _raw in files] == ["20210615_EL-DAM_Results_EN_v01.xlsx"]


def _daily_page(days: list[str]) -> str:
    return "".join(
        f'<a href="/c/document_library/get_file?uuid=u{day}&groupId=1">'
        f"&nbsp; {day}_EL-DAM_Results_EN_v01</a>"
        f'<a href="/c/document_library/get_file?uuid=n{day}&groupId=1">{day}_EL-DAM_NDPS_EN_v01</a>'
        for day in days
    )


@responses.activate
def test_daily_pages_are_walked_back_to_the_start_day(tmp_path: Path) -> None:
    pages = {
        "1": ["20261215", "20261214", "20261213"],
        "2": ["20261212", "20261211", "20261210"],
        "3": ["20261209"],
    }
    served: list[str] = []

    def page(request: PreparedRequest) -> tuple[int, dict[str, str], str]:
        query = parse_qs(urlparse(str(request.url)).query)
        cur = query[f"_{henex.RESULTS_PORTLET}_cur"][0]
        served.append(cur)
        return 200, {}, _daily_page(pages[cur])

    responses.get(henex.ARCHIVE_PAGE, body=ARCHIVE_PAGE)
    responses.add_callback(responses.GET, henex.DAILY_PAGE, callback=page)
    body = {day: henex_file("20250930") for p in pages.values() for day in p}
    responses.add_callback(
        responses.GET,
        re.compile(rf"{henex.BASE_URL}/c/document_library/get_file\?uuid=u\d+.*"),
        callback=lambda r: (200, {}, body[str(r.url).split("uuid=u")[1][:8]]),
    )
    session = make_session()
    files = list(henex.fetch_results(session, date(2026, 12, 11), date(2026, 12, 14), tmp_path))
    assert [name for name, _raw in files] == [
        "20261211_EL-DAM_Results_EN_v01.xlsx",
        "20261212_EL-DAM_Results_EN_v01.xlsx",
        "20261213_EL-DAM_Results_EN_v01.xlsx",
    ]
    assert served == ["1", "2"]


@responses.activate
def test_days_missing_from_an_archive_come_from_the_daily_page(tmp_path: Path) -> None:
    archive = _zip({"Results/DAM/20241027_EL-DAM_Results_EN_v01.xlsx": b"in the zip"})
    responses.get(henex.ARCHIVE_PAGE, body=ARCHIVE_PAGE)
    responses.get(f"{henex.BASE_URL}/el/c/document_library/get_file", body=archive)
    responses.get(henex.DAILY_PAGE, body=_daily_page(["20241028"]))
    responses.get(re.compile(rf"{henex.BASE_URL}/c/document_library/get_file.*"), body=b"daily")
    files = list(
        henex.fetch_results(make_session(), date(2024, 10, 27), date(2024, 10, 30), tmp_path)
    )
    assert files == [
        ("20241027_EL-DAM_Results_EN_v01.xlsx", b"in the zip"),
        ("20241028_EL-DAM_Results_EN_v01.xlsx", b"daily"),
    ]


@responses.activate
def test_html_answer_for_an_archive_is_not_cached(tmp_path: Path) -> None:
    responses.get(henex.ARCHIVE_PAGE, body=ARCHIVE_PAGE)
    responses.get(f"{henex.BASE_URL}/el/c/document_library/get_file", body="<html>busy</html>")
    with pytest.raises(henex.HenexError, match="not a zip file"):
        list(henex.fetch_results(make_session(), date(2024, 10, 27), date(2024, 10, 28), tmp_path))
    assert list((tmp_path / "henex").iterdir()) == []


@responses.activate
def test_error_status_for_a_page_is_a_fetch_error(tmp_path: Path) -> None:
    responses.get(henex.ARCHIVE_PAGE, status=403)
    with pytest.raises(FetchError, match="403"):
        list(henex.fetch_results(make_session(), date(2024, 10, 27), date(2024, 10, 28), tmp_path))


@pytest.mark.parametrize("raw", [b"not an excel file", henex_file("20250930")[:2000]])
def test_unreadable_files_are_henex_errors(raw: bytes) -> None:
    with pytest.raises(henex.HenexError, match=NAME):
        henex.parse_results(raw, NAME)


def test_a_file_must_hold_the_day_of_its_name() -> None:
    with pytest.raises(henex.HenexError, match="holds the day 2025-09-30"):
        henex.parse_results(henex_file("20250930"), _name("20250929"))


@responses.activate
def test_daily_page_without_results_links_is_an_error(tmp_path: Path) -> None:
    responses.get(henex.ARCHIVE_PAGE, body=ARCHIVE_PAGE)
    responses.get(henex.DAILY_PAGE, body="<html></html>")
    session = make_session()
    with pytest.raises(henex.HenexError, match="page layout"):
        list(henex.fetch_results(session, date(2026, 12, 13), date(2026, 12, 14), tmp_path))
