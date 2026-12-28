"""The ADMIE requirements and unit availability files."""

import warnings
from datetime import UTC, date, datetime, timedelta
from io import BytesIO

import pandas as pd
import pytest
from helpers import ADMIE, Cells, edited

from epp.ingest import admie
from epp.ingest.checks import run_checks
from epp.timegrid import MARKET_TZ, Vintage, day_bounds

ISSUED = datetime(2026, 1, 1, tzinfo=UTC)
ONE_DAY = timedelta(days=1)
REQUIREMENT_SERIES = {
    "admie.res_forecast_isp",
    "admie.load_forecast_isp",
    "admie.mandatory_hydro",
    "admie.commissioning",
    "admie.reserve_up",
    "admie.reserve_down",
}
AVAILABILITY_SERIES = {"admie.available_lignite", "admie.available_gas", "admie.available_hydro"}
# Row and column (0-based) of cells in the recorded files.
MANDATORY_HYDRO_HEADER = 9
COMMISSIONING_HEADER = 29
RESERVE_UP_FCR = 33
FIRST_VALUE = 2


def _day(name: str) -> date:
    return date(int(name[:4]), int(name[4:6]), int(name[6:8]))


def _raw(name: str) -> bytes:
    return (ADMIE / name).read_bytes()


def _item(name: str, day: date | None = None) -> admie.ListedFile:
    return admie.ListedFile(f"https://example.invalid/{name}", day or _day(name), ISSUED)


def _requirements(
    name: str, cells: Cells | None = None, day: date | None = None
) -> dict[str, Vintage]:
    raw = edited(_raw(name), cells) if cells else _raw(name)
    return admie.parse_requirements(raw, _item(name, day))


def _availability(
    name: str, cells: Cells | None = None, day: date | None = None
) -> dict[str, Vintage]:
    raw = edited(_raw(name), cells) if cells else _raw(name)
    return admie.parse_availability(raw, _item(name, day))


def _values(vintage: Vintage) -> list[float]:
    return [p.value for p in vintage.points]


def _sheet(name: str) -> pd.DataFrame:
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", message="Workbook contains no default style")
        return pd.read_excel(BytesIO(_raw(name)), header=None)


REQUIREMENT_FILES = [
    ("20230615_ISP1Requirements_01.xlsx", 48, 30),
    ("20250330_ISP1Requirements_01.xlsx", 46, 30),
    ("20251001_ISP1Requirements_01.xlsx", 96, 15),
    ("20251026_ISP1Requirements_01.xlsx", 100, 15),
]


@pytest.mark.parametrize(("name", "count", "minutes"), REQUIREMENT_FILES)
def test_requirements_cover_their_brussels_day(name: str, count: int, minutes: int) -> None:
    vintages = _requirements(name)
    assert set(vintages) == REQUIREMENT_SERIES
    day = _day(name)
    for series_id, vintage in vintages.items():
        assert (vintage.day, vintage.issued_at) == (day, ISSUED)
        assert len(vintage.points) == count
        assert {p.resolution_minutes for p in vintage.points} == {minutes}
        assert vintage.points[0].ts_utc == day_bounds(day, MARKET_TZ)[0]
        run_checks(series_id, vintage.points, day, day + timedelta(days=1))


@pytest.mark.parametrize(("name", "count", "minutes"), REQUIREMENT_FILES)
def test_requirement_sums_match_the_total_system_rows_of_the_file(
    name: str, count: int, minutes: int
) -> None:
    sheet = _sheet(name)
    vintages = _requirements(name)
    for section, series_id in [
        ("Mandatory Hydro", "admie.mandatory_hydro"),
        ("Commissioning", "admie.commissioning"),
    ]:
        start = int(sheet.index[sheet[0] == section][0])
        total = int(sheet.index[(sheet[0] == "Total System") & (sheet.index > start)][0])
        row = sheet.iloc[total, FIRST_VALUE : FIRST_VALUE + count].astype(float)
        assert _values(vintages[series_id]) == row.tolist()


@pytest.mark.parametrize(("name", "count", "minutes"), REQUIREMENT_FILES)
def test_the_isp_forecasts_match_the_rows_of_the_file(name: str, count: int, minutes: int) -> None:
    sheet = _sheet(name)
    vintages = _requirements(name)
    res_start = int(sheet.index[sheet[0] == "RES Forecast"][0])
    load_start = int(sheet.index[sheet[0] == "Non-Dispatchable Load Forecast"][0])
    res_total = int(sheet.index[(sheet[0] == "Total System") & (sheet.index > res_start)][0])
    load_total = int(sheet.index[(sheet[0] == "Total System") & (sheet.index > load_start)][0])
    columns = slice(FIRST_VALUE, FIRST_VALUE + count)
    res = sheet.iloc[res_total, columns].astype(float).tolist()
    assert _values(vintages["admie.res_forecast_isp"]) == res
    # The load is the row "Non-Dispatcheble Load", not the total, which adds the losses.
    row = int(sheet.index[sheet[0] == "Non-Dispatcheble Load"][0])
    assert load_start < row < load_total
    load = sheet.iloc[row, columns].astype(float).tolist()
    assert _values(vintages["admie.load_forecast_isp"]) == load


def test_the_load_forecast_leaves_out_the_losses() -> None:
    vintages = _requirements("20230615_ISP1Requirements_01.xlsx")
    # 4070 MW load and 85 MW losses at 00:00, the total is 4155 MW.
    assert _values(vintages["admie.load_forecast_isp"])[:2] == [4070.0, 3980.0]
    assert _values(vintages["admie.res_forecast_isp"])[:3] == [410.0, 410.0, 420.0]


@pytest.mark.parametrize(
    ("series_id", "category"),
    [
        ("admie.load_forecast_isp", "Load"),
        ("admie.res_forecast_isp", "RES"),
    ],
)
def test_the_isp_forecast_equals_the_forecast_file_of_the_same_day(
    series_id: str, category: str
) -> None:
    name = "20251001_ISP1Requirements_01.xlsx"
    forecast = admie.parse_forecast(
        _raw(f"20251001_ISP1DayAhead{category}Forecast_01.xlsx"), _item("20251001_x")
    )
    assert [(p.ts_utc, p.value) for p in _requirements(name)[series_id].points] == [
        (p.ts_utc, p.value) for p in forecast.points
    ]


@pytest.mark.parametrize(
    ("series_id", "category"),
    [
        ("admie.load_forecast_isp", "Load"),
        ("admie.res_forecast_isp", "RES"),
    ],
)
def test_on_the_autumn_day_only_the_first_pass_of_the_repeated_hour_differs(
    series_id: str, category: str
) -> None:
    # The forecast file has one value per wall-clock quarter-hour and the parser stores it for both
    # passes of 02:00 to 02:45. The requirements file has its own columns, so its first pass
    # (00:00Z to 00:45Z) can differ, while its second pass (01:00Z to 01:45Z) is the forecast.
    forecast = admie.parse_forecast(
        _raw(f"20251026_ISP1DayAhead{category}Forecast_01.xlsx"), _item("20251026_x")
    )
    expected = {p.ts_utc: p.value for p in forecast.points}
    points = _requirements("20251026_ISP1Requirements_01.xlsx")[series_id].points
    different = [p.ts_utc for p in points if p.value != expected[p.ts_utc]]
    assert different == [
        datetime(2025, 10, 26, 0, minute, tzinfo=UTC) for minute in (0, 15, 30, 45)
    ]


def test_a_commissioning_section_can_have_two_units() -> None:
    # 2023-06-15: PTOLEMAIDA5 308 MW and AG_NIKOLAOS2 320 MW at 00:00, the second alone at 23:30.
    commissioning = _values(
        _requirements("20230615_ISP1Requirements_01.xlsx")["admie.commissioning"]
    )
    assert (commissioning[0], commissioning[-1]) == (628.0, 400.0)


def test_requirement_values_of_each_series_by_hand() -> None:
    vintages = _requirements("20230615_ISP1Requirements_01.xlsx")
    assert _values(vintages["admie.mandatory_hydro"])[24] == 64.0
    # FCR 53 + aFRR 220 + mFRR 220 up, FCR 53 + aFRR 120 + mFRR 180 down. Spinning RR and RR are 0.
    assert _values(vintages["admie.reserve_up"])[0] == 493.0
    assert _values(vintages["admie.reserve_down"])[0] == 353.0


def test_spring_day_has_46_half_hours_and_skips_the_missing_hour() -> None:
    vintages = _requirements("20250330_ISP1Requirements_01.xlsx")
    up = vintages["admie.reserve_up"].points
    assert len(up) == 46
    # The columns jump from 01:30 to 03:00, which is 01:00Z.
    assert up[3].ts_utc == datetime(2025, 3, 30, 0, 30, tzinfo=UTC)
    assert up[4].ts_utc == datetime(2025, 3, 30, 1, 0, tzinfo=UTC)
    assert (up[0].value, up[4].value) == (583.0, 533.0)


def test_autumn_day_has_100_quarter_hours_with_the_repeated_hour() -> None:
    vintages = _requirements("20251026_ISP1Requirements_01.xlsx")
    hydro = vintages["admie.mandatory_hydro"].points
    assert len(hydro) == 100
    # The labels 02:00 to 02:45 appear twice, at 00:00Z and again at 01:00Z.
    assert hydro[8].ts_utc == datetime(2025, 10, 26, 0, 0, tzinfo=UTC)
    assert hydro[12].ts_utc == datetime(2025, 10, 26, 1, 0, tzinfo=UTC)
    assert (hydro[-1].ts_utc, hydro[-1].value) == (datetime(2025, 10, 26, 22, 45, tzinfo=UTC), 40.0)
    assert vintages["admie.reserve_up"].points[0].value == 663.0


def test_first_quarter_hour_day() -> None:
    vintages = _requirements("20251001_ISP1Requirements_01.xlsx")
    assert vintages["admie.reserve_up"].points[0].value == 653.0
    assert vintages["admie.reserve_down"].points[0].value == 353.0


def test_a_blank_unit_row_with_zeros_counts_as_zero() -> None:
    # Many files hold one row of zeros with no unit name in an empty Commissioning section.
    name = "20250330_ISP1Requirements_01.xlsx"
    blanked = {(30, 1): None}
    assert _values(_requirements(name, blanked)["admie.commissioning"]) == [0.0] * 46


@pytest.mark.parametrize(
    ("name", "series", "expected"),
    [
        (
            "20201101_ISP1UnitAvailabilities_01.xlsx",
            {
                "admie.available_lignite": 3362.0,
                "admie.available_gas": 4361.1,
                "admie.available_hydro": 3170.7,
            },
            datetime(2020, 10, 31, 23, tzinfo=UTC),
        ),
        (
            "20261209_ISP1UnitAvailabilities_01.xlsx",
            {
                "admie.available_lignite": 595.0,
                "admie.available_gas": 5089.0,
                "admie.available_hydro": 2582.6,
            },
            datetime(2026, 12, 8, 23, tzinfo=UTC),
        ),
    ],
)
def test_availability_sums_the_estimate_per_fuel_by_hand(
    name: str, series: dict[str, float], expected: datetime
) -> None:
    # 2020-11-01 lignite: 274 + 274 + 283 + 283 + 342 + 280 + 280 + 255 + 256 + 273 + 273 + 289.
    vintages = _availability(name)
    assert {s for s in vintages if s not in admie.UNIT_SERIES} == AVAILABILITY_SERIES
    for series_id, total in series.items():
        vintage = vintages[series_id]
        assert len(vintage.points) == 1
        point = vintage.points[0]
        assert point.value == pytest.approx(total)
        assert (point.ts_utc, point.resolution_minutes) == (expected, 1440)
        assert (vintage.day, vintage.issued_at) == (_day(name), ISSUED)
        run_checks(series_id, vintage.points, vintage.day, vintage.day + timedelta(days=1))


@pytest.mark.parametrize(
    "name",
    ["20201101_ISP1UnitAvailabilities_01.xlsx", "20261209_ISP1UnitAvailabilities_01.xlsx"],
)
def test_the_units_of_each_fuel_sum_to_the_fuel(name: str) -> None:
    vintages = _availability(name)
    units = {s: v for s, v in vintages.items() if s in admie.UNIT_SERIES}
    sums = dict.fromkeys(AVAILABILITY_SERIES, 0.0)
    for unit, fuel in admie.FUEL_BY_UNIT.items():
        if vintage := units.get(admie.unit_series_id(unit)):
            sums[fuel] += vintage.points[0].value
            run_checks(admie.unit_series_id(unit), vintage.points, _day(name), _day(name) + ONE_DAY)
    for fuel, total in sums.items():
        assert vintages[fuel].points[0].value == pytest.approx(total)
    # Every unit row of the file has a series, and no other unit does.
    sheet = _sheet(name)
    listed = sheet[pd.to_numeric(sheet[0], errors="coerce").notna()][1].dropna()
    assert set(units) == {admie.unit_series_id(str(unit).strip()) for unit in listed}


def test_the_value_of_a_unit_is_the_estimate_of_its_row() -> None:
    vintages = _availability("20201101_ISP1UnitAvailabilities_01.xlsx")
    assert _values(vintages["admie.available_unit.ag_dimitrios1"]) == [274.0]


def test_the_solar_aggregator_is_left_out() -> None:
    name = "20201101_ISP1UnitAvailabilities_01.xlsx"
    without = _availability(name, {(5, 1): "DUF_BZ1_01_IR_PV"})
    whole = _availability(name)
    dropped = "admie.available_unit.ag_dimitrios2"
    assert whole.keys() - without.keys() == {dropped}
    assert without.keys() <= whole.keys()
    [rest], [all_], [one] = (
        _values(whole_or[series])
        for whole_or, series in (
            (without, "admie.available_lignite"),
            (whole, "admie.available_lignite"),
            (whole, dropped),
        )
    )
    assert rest == pytest.approx(all_ - one)


def test_a_unit_listed_twice_is_summed() -> None:
    name = "20201101_ISP1UnitAvailabilities_01.xlsx"
    vintages = _availability(name, {(5, 1): "AG_DIMITRIOS1"})
    assert _values(vintages["admie.available_unit.ag_dimitrios1"]) == [548.0]
    assert "admie.available_unit.ag_dimitrios2" not in vintages
    assert _values(vintages["admie.available_lignite"]) == [pytest.approx(3362.0)]


@pytest.mark.parametrize(
    ("day", "minutes", "start"),
    [
        (date(2025, 3, 30), 1380, datetime(2025, 3, 29, 23, tzinfo=UTC)),
        (date(2025, 10, 26), 1500, datetime(2025, 10, 25, 22, tzinfo=UTC)),
    ],
)
def test_the_daily_value_of_a_clock_change_day_has_the_length_of_the_day(
    day: date, minutes: int, start: datetime
) -> None:
    name = "20261209_ISP1UnitAvailabilities_01.xlsx"
    header = {(2, 3): f"for {day:%d/%m/%Y}"}
    for vintage in _availability(name, header, day).values():
        assert [(p.ts_utc, p.resolution_minutes) for p in vintage.points] == [(start, minutes)]
        run_checks("admie.available_gas", vintage.points, day, day + timedelta(days=1))


def test_the_unit_map_has_no_unit_twice() -> None:
    units = [unit for text in admie._FUEL_UNITS.values() for unit in text.split()]
    assert len(units) == len(set(units)) == len(admie.FUEL_BY_UNIT)
    assert len(set(admie.UNIT_SERIES)) == len(units)


@pytest.mark.parametrize(
    ("cells", "message"),
    [
        ({(4, 1): "NEWPLANT"}, "unknown unit 'NEWPLANT'"),
        ({(4, 3): None}, "AG_DIMITRIOS1 has a blank or non-numeric value at position 1"),
        ({(5, 3): "n/a"}, "AG_DIMITRIOS2 has a blank or non-numeric value at position 1"),
        ({(1, 3): None}, "no column 'Max NetCAP Available Estimation'"),
        ({(2, 3): "01/11/2020"}, "not 'for DD/MM/YYYY'"),
    ],
)
def test_a_bad_availability_file_fails_with_a_clear_message(cells: Cells, message: str) -> None:
    with pytest.raises(admie.AdmieError, match=message):
        _availability("20201101_ISP1UnitAvailabilities_01.xlsx", cells)


def test_an_availability_file_must_hold_the_day_it_is_listed_for() -> None:
    name = "20201101_ISP1UnitAvailabilities_01.xlsx"
    with pytest.raises(admie.AdmieError, match="holds the day 2020-11-01, not 2020-11-02"):
        _availability(name, day=date(2020, 11, 2))


def test_a_requirements_file_must_hold_the_day_it_is_listed_for() -> None:
    name = "20251001_ISP1Requirements_01.xlsx"
    with pytest.raises(admie.AdmieError, match="holds the day 2025-10-01, not 2025-10-02"):
        _requirements(name, day=date(2025, 10, 2))


@pytest.mark.parametrize(
    ("cells", "message"),
    [
        ({(30, 0): None, (29, 0): None}, "no section 'Commissioning'"),
        ({(32, 0): "Reserves"}, "no section 'Reserve Requirements'"),
        ({(MANDATORY_HYDRO_HEADER, 3): "00:45"}, "column 2 is labelled 00:45, expected 00:30"),
        ({(COMMISSIONING_HEADER, 6): "03:15"}, "column 5 is labelled 03:15, expected 03:00"),
        (
            {(MANDATORY_HYDRO_HEADER, 5): "Total"},
            "section 'Mandatory Hydro' has 3 intervals, 2025-03-30 has 46",
        ),
        ({(MANDATORY_HYDRO_HEADER, 48): None}, "has no 'Total' column"),
        ({(28, 0): None}, "section 'Mandatory Hydro' has no 'Total System' row"),
        ({(4, 0): None}, "section 'RES Forecast' has no 'Total System' row"),
        (
            {(6, 0): "Load"},
            "section 'Non-Dispatchable Load Forecast' has no 'Non-Dispatcheble Load' row",
        ),
        ({(6, 4): None}, "Non-Dispatcheble Load has a blank or non-numeric value at position 3"),
        ({(10, 4): None}, "KREMASTA has a blank or non-numeric value at position 3"),
        ({(RESERVE_UP_FCR, 3): "n/a"}, "Up FCR has a blank or non-numeric value at position 2"),
        ({(RESERVE_UP_FCR + 1, 1): "aFRR2"}, "no Up aFRR row"),
    ],
)
def test_a_bad_requirements_file_fails_with_a_clear_message(cells: Cells, message: str) -> None:
    with pytest.raises(admie.AdmieError, match=message):
        _requirements("20250330_ISP1Requirements_01.xlsx", cells)


def test_a_file_that_is_not_a_workbook_is_an_admie_error() -> None:
    with pytest.raises(admie.AdmieError, match=r"https://example\.invalid/x"):
        admie.parse_availability(
            b"nope", admie.ListedFile("https://example.invalid/x", date(2020, 11, 1), ISSUED)
        )


@pytest.mark.parametrize(
    ("day", "closure"),
    [
        (date(2025, 10, 1), datetime(2025, 9, 30, 10, tzinfo=UTC)),
        (date(2026, 12, 9), datetime(2026, 12, 8, 11, tzinfo=UTC)),
    ],
)
def test_gate_closure_is_13_athens_time_the_day_before(day: date, closure: datetime) -> None:
    assert admie.gate_closure(day) == closure


def test_every_category_names_its_series() -> None:
    assert {name: category.series_ids for name, category in admie.CATEGORIES.items()} == {
        "ISP1DayAheadLoadForecast": ("admie.load_forecast",),
        "ISP1DayAheadRESForecast": ("admie.res_forecast",),
        "ISP1Requirements": (
            "admie.res_forecast_isp",
            "admie.load_forecast_isp",
            "admie.mandatory_hydro",
            "admie.commissioning",
            "admie.reserve_up",
            "admie.reserve_down",
        ),
        "ISP1UnitAvailabilities": (
            "admie.available_lignite",
            "admie.available_gas",
            "admie.available_hydro",
            *admie.UNIT_SERIES,
        ),
    }
    stored_by = {name: c.stored_by for name, c in admie.CATEGORIES.items() if c.stored_by}
    assert stored_by == {"ISP1UnitAvailabilities": admie.UNIT_SERIES}
    gated = [name for name, category in admie.CATEGORIES.items() if category.before_gate]
    assert gated == ["ISP1Requirements", "ISP1UnitAvailabilities"]


def test_an_availability_file_without_unit_rows_fails() -> None:
    blank = {(row, 0): None for row in range(4, 48)}
    with pytest.raises(admie.AdmieError, match="no unit rows"):
        _availability("20201101_ISP1UnitAvailabilities_01.xlsx", blank)


def test_a_workbook_with_two_sheets_fails() -> None:
    buffer = BytesIO()
    with pd.ExcelWriter(buffer) as writer:
        pd.DataFrame([[1]]).to_excel(writer, sheet_name="a", header=False, index=False)
        pd.DataFrame([[2]]).to_excel(writer, sheet_name="b", header=False, index=False)
    item = admie.ListedFile("https://example.invalid/x", date(2025, 10, 1), ISSUED)
    with pytest.raises(admie.AdmieError, match="expected one sheet, found 2"):
        admie.parse_requirements(buffer.getvalue(), item)
