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
from epp.timegrid import MARKET_TZ, Point, Vintage, day_bounds

_GET = "/el/c/document_library/get_file?groupId=1&uuid="
ARCHIVE_PAGE = (
    f'<a href="{_GET}aaa">2024_EL-DAM-IDAs-CRIDAs_Results</a>'
    f'<a href="{_GET}bbb">2024_EL-DAM-IDAs-CRIDAs_PrelimResults</a>'
    f'<a href="{_GET}ccc">2021_EL-DAM-CRIDAs_LIDAs_Results</a>'
)


NAME = "20250930_EL-DAM_Results_EN_v01.xlsx"


def _name(day: str) -> str:
    return f"{day}_EL-DAM_Results_EN_v01.xlsx"


def _price(raw: bytes) -> list[Point]:
    return henex.parse_results(raw, NAME)[henex.SERIES_ID].points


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
    vintages = henex.parse_results(henex_file(day), _name(day))
    assert set(vintages) == set(henex.SERIES_IDS)
    for series_id, vintage in vintages.items():
        assert vintage.day == date.fromisoformat(day)
        assert vintage.issued_at == issued_at
        assert len(vintage.points) == count
        assert {p.resolution_minutes for p in vintage.points} == {minutes}
        start, _end = day_bounds(vintage.day, MARKET_TZ)
        assert vintage.points[0].ts_utc == start
        run_checks(series_id, vintage.points, vintage.day, vintage.day + timedelta(days=1))


def test_repeated_autumn_hour_keeps_both_prices_in_order() -> None:
    # 2024-10-27: the label 02:00 appears twice, 02:00 CEST (00:00Z) and 02:00 CET (01:00Z).
    points = {
        p.ts_utc: p.value
        for p in henex.parse_results(henex_file("20241027"), _name("20241027"))[
            henex.SERIES_ID
        ].points
    }
    assert points[datetime(2024, 10, 27, 0, tzinfo=UTC)] == 82.23
    assert points[datetime(2024, 10, 27, 1, tzinfo=UTC)] == 80.43


def test_price_is_the_domestic_price_when_border_rows_differ() -> None:
    raw = henex_workbook(
        [("LOAD", 0, 50.0), ("SUPPLY", 0, 50.0), ("GR-IT", 0, 77.0), ("LOAD", 1, 60.0)]
    )
    assert [p.value for p in _price(raw)] == [50.0, 60.0]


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


SUPPLY = [
    "henex.volume.lignite",
    "henex.volume.natural_gas",
    "henex.volume.hydro",
    "henex.volume.res",
    "henex.volume.crete_conventional",
    "henex.volume.storage",
]
IMPORTS = [f"henex.net_import.{zone}" for zone in ("al", "bg", "it", "mk", "tr")]
BALANCE_TOLERANCE = 1.0
FIXTURE_DAYS = ["20241027", "20250930", "20251001", "20251026", "20260329"]


def _volumes(vintages: dict[str, Vintage], series_id: str) -> list[float]:
    return [p.value for p in vintages[series_id].points]


def _first_volumes(raw: bytes, name: str = NAME) -> dict[str, float]:
    """Return the volume of every series in the first interval."""
    vintages = henex.parse_results(raw, name)
    return {sid.removeprefix("henex."): v.points[0].value for sid, v in vintages.items()}


@pytest.mark.parametrize("day", FIXTURE_DAYS)
def test_volumes_balance_in_every_interval_of_the_recorded_files(day: str) -> None:
    vintages = henex.parse_results(henex_file(day), _name(day))
    series = {sid: _volumes(vintages, sid) for sid in henex.VOLUME_SERIES_IDS}
    other = series[henex.OTHER_SERIES]
    for index, load in enumerate(series[henex.LOAD_SERIES]):
        supply = sum(series[sid][index] for sid in SUPPLY)
        imports = sum(series[sid][index] for sid in IMPORTS)
        # The files are rounded, so the sides agree within a fraction of a MW.
        assert supply + imports + other[index] == pytest.approx(load, abs=BALANCE_TOLERANCE)
    assert other == [0.0] * len(other)


def test_the_volumes_of_one_interval_by_hand() -> None:
    # 2024-10-27 00:00 CEST. RES 2051.899 + CRETE RENEWABLES 55 sold, 9 bought. Load is HV
    # 846.533 + LV 2222.069 + MV 919.387 + CRETE LOAD 249.999 + LOSSES 138.5. There is no Big
    # Hydro row, so the hydro volume is 0.
    first = _first_volumes(henex_file("20241027"), _name("20241027"))
    assert first == pytest.approx(
        {
            "day_ahead_price": 92.55,
            "volume.lignite": 170.0,
            "volume.natural_gas": 1943.23,
            "volume.hydro": 0.0,
            "volume.res": 2097.899,
            "volume.crete_conventional": 84.5,
            "volume.load": 4376.488,
            "volume.storage": 0.0,
            "volume.other": 0.0,
            "net_import.al": 89.0 - 145.0,
            "net_import.bg": 423.9,
            "net_import.it": -500.0,
            "net_import.mk": 172.0 - 109.0,
            "net_import.tr": 150.0,
        }
    )


def test_the_repeated_autumn_hour_has_its_own_volumes() -> None:
    vintages = henex.parse_results(henex_file("20241027"), _name("20241027"))
    first = datetime(2024, 10, 27, 0, tzinfo=UTC)
    second = datetime(2024, 10, 27, 1, tzinfo=UTC)
    load = {p.ts_utc: p.value for p in vintages["henex.volume.load"].points}
    assert load[first] != load[second]


def test_an_interval_with_no_row_for_a_series_is_zero_not_a_gap() -> None:
    raw = henex_workbook(
        [("LOAD", 0, 50.0), ("LOAD", 1, 50.0)],
        trades=[("Sell", "SUPPLY", "Natural Gas", 0, 30.0)],
    )
    vintages = henex.parse_results(raw, NAME)
    assert _volumes(vintages, "henex.volume.natural_gas") == [30.0, 0.0]
    assert _volumes(vintages, "henex.net_import.tr") == [0.0, 0.0]
    assert _volumes(vintages, "henex.volume.load") == [10.0, 10.0]


def test_signs_of_supply_load_and_border_rows() -> None:
    raw = henex_workbook(
        [("LOAD", 0, 50.0)],
        trades=[
            ("Sell", "SUPPLY", "RES", 0, 100.0),
            ("Buy", "SUPPLY", "RES", 0, 30.0),
            ("Sell", "SUPPLY", "CRETE RENEWABLES", 0, 5.0),
            ("Sell", "LOAD", "PUMP", 0, 2.0),
            ("Sell", "AL-GR", "Imports", 0, 70.0),
            ("Buy", "GR-AL", "Exports", 0, 20.0),
            ("Buy", "GR-TR", "Exports", 0, 8.0),
        ],
    )
    first = _first_volumes(raw)
    assert first["volume.res"] == 75.0
    assert first["volume.load"] == 10.0 - 2.0
    assert first["net_import.al"] == 50.0
    assert first["net_import.tr"] == -8.0
    assert first["volume.other"] == 0.0


def test_batteries_are_positive_when_they_supply(caplog: pytest.LogCaptureFixture) -> None:
    raw = henex_workbook(
        [("LOAD", 0, 50.0), ("LOAD", 1, 50.0)],
        trades=[
            ("Buy", "STORAGE", "Storage", 0, 40.0),
            ("Sell", "STORAGE", "Storage", 1, 25.0),
            ("Buy", "STORAGE", "Storage", 1, 5.0),
        ],
    )
    with caplog.at_level("WARNING"):
        vintages = henex.parse_results(raw, NAME)
    assert _volumes(vintages, "henex.volume.storage") == [-40.0, 20.0]
    assert _volumes(vintages, "henex.volume.other") == [0.0, 0.0]
    assert caplog.records == []


def test_an_unknown_classification_goes_to_other_with_one_warning(
    caplog: pytest.LogCaptureFixture,
) -> None:
    raw = henex_workbook(
        [("LOAD", 0, 50.0), ("LOAD", 1, 50.0)],
        trades=[
            ("Sell", "SUPPLY", "Solar", 0, 12.0),
            ("Sell", "SUPPLY", "Solar", 1, 13.0),
            ("Buy", "SUPPLY", "Wave", 1, 1.0),
            ("Sell", "GR-XX", "Imports", 0, 4.0),
        ],
    )
    with caplog.at_level("WARNING"):
        vintages = henex.parse_results(raw, NAME)
    assert _volumes(vintages, "henex.volume.other") == [16.0, 12.0]
    warnings_ = [r.getMessage() for r in caplog.records if r.levelname == "WARNING"]
    assert len(warnings_) == 1
    for named in ("SUPPLY / Solar / Sell", "SUPPLY / Wave / Buy", "GR-XX / Imports / Sell"):
        assert named in warnings_[0]
    assert NAME in warnings_[0]


def test_a_border_row_on_the_wrong_side_goes_to_other(caplog: pytest.LogCaptureFixture) -> None:
    # The Italy rows of 2020-12-16 and 2020-12-17 have these: Buy on IT-GR and Sell on GR-IT.
    raw = henex_workbook(
        [("LOAD", 0, 50.0)],
        trades=[("Buy", "IT-GR", "Imports", 0, 5.0), ("Sell", "GR-IT", "Exports", 0, 3.0)],
    )
    with caplog.at_level("WARNING"):
        first = _first_volumes(raw)
    assert first["net_import.it"] == 0.0
    assert first["volume.other"] == -2.0
    assert "IT-GR / Imports / Buy" in caplog.text


def test_an_empty_classification_in_2020_goes_to_other_without_a_warning(
    caplog: pytest.LogCaptureFixture,
) -> None:
    raw = henex_workbook(
        [("LOAD", 0, 50.0)], trades=[("Sell", "SUPPLY", "", 0, 7.0)], day="2020-12-01"
    )
    with caplog.at_level("WARNING"):
        first = _first_volumes(raw, "20201201_EL-DAM_Results_EN_v01.xlsx")
    assert first["volume.other"] == 7.0
    assert caplog.records == []


def test_an_empty_classification_after_2020_is_a_warning(caplog: pytest.LogCaptureFixture) -> None:
    raw = henex_workbook([("LOAD", 0, 50.0)], trades=[("Sell", "SUPPLY", "", 0, 7.0)])
    with caplog.at_level("WARNING"):
        assert _first_volumes(raw)["volume.other"] == 7.0
    assert "SUPPLY / (empty) / Sell" in caplog.text


@pytest.mark.parametrize(
    ("trades", "message"),
    [
        ([("Hold", "SUPPLY", "RES", 0, 1.0)], r"unknown side \['Hold'\]"),
        ([("Sell", "SUPPLY", "RES", 0, float("nan"))], "no TOTAL_TRADES"),
        ([("Sell", "AL-GR", "Imports", 5, 1.0)], "interval that has no price"),
    ],
)
def test_unusable_volume_rows_fail_the_file(
    trades: list[tuple[str, str, str, int, float]], message: str
) -> None:
    raw = henex_workbook([("LOAD", 0, 50.0)], trades=trades)
    with pytest.raises(henex.HenexError, match=message):
        henex.parse_results(raw, NAME)
