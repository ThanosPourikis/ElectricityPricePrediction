"""ADMIE (IPTO) day-ahead files: load and RES forecasts, ISP requirements, unit availability.

Data by ADMIE / IPTO (https://www.admie.gr/). Each listed file is one version for one delivery
day; ``file_published`` (Athens time) is when it came out. ``CATEGORIES`` (at the end of the
module) says which series and parser each file category has.
"""

import logging
import warnings
import zipfile
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from io import BytesIO
from typing import Final
from zoneinfo import ZoneInfo

import numpy as np
import numpy.typing as npt
import pandas as pd

from epp.errors import EppError
from epp.ingest.web import LimitedSession, get
from epp.timegrid import MARKET_TZ, Point, Vintage, daily_point, day_bounds

logger = logging.getLogger(__name__)

LIST_URL: Final = "https://www.admie.gr/getOperationMarketFilewRange"
ATHENS: Final = ZoneInfo("Europe/Athens")
# The day-ahead gate closes at 13:00 Athens time on the day before delivery. A later version
# cannot be used for a day-ahead forecast.
GATE_CLOSURE_TIME: Final = time(13)
# The requirements files have 15 minute intervals from this delivery day, 30 minute before it.
QUARTER_HOUR_START: Final = date(2025, 10, 1)
# Rows in a sheet of the layout from 2025-10-01 (15 minutes) and of the older one (30 minutes).
NEW_LAYOUT_ROWS: Final = 2
OLD_LAYOUT_ROWS: Final = 4
# The listing accepts about two years per request; a year is safe.
CHUNK: Final = timedelta(days=365)
# The listing sometimes answers an HTML page with HTTP 200; the same request works moments later.
# The host's request budget (``ratelimit.HOST_RATES``) spaces the attempts.
LISTING_ATTEMPTS: Final = 5


class AdmieError(EppError):
    """An ADMIE listing or file could not be used."""


@dataclass(frozen=True)
class ListedFile:
    """One entry of the file listing."""

    url: str
    day: date
    published: datetime


def fetch_listing(session: LimitedSession, category: str, start: date, end: date) -> list[object]:
    params: dict[str, str | int] = {
        "dateStart": start.isoformat(),
        "dateEnd": end.isoformat(),
        "FileCategory": category,
    }
    for attempt in range(1, LISTING_ATTEMPTS + 1):
        try:
            body = get(session, LIST_URL, params).json()
        except ValueError:
            logger.warning("ADMIE answered without JSON, attempt %d", attempt)
            continue
        if not isinstance(body, list):
            msg = f"ADMIE listing for {category} is not a list"
            raise AdmieError(msg)
        return list[object](body)
    msg = f"ADMIE answered {LISTING_ATTEMPTS} times without JSON for {category} {start} to {end}"
    raise AdmieError(msg)


def list_files(session: LimitedSession, category: str, start: date, end: date) -> list[ListedFile]:
    """List the versions published for the delivery days ``[start, end)``.

    ``file_published`` has minute resolution and is part of the stored key, so of several uploads
    published in the same minute only the last one (highest ``_NN`` in the name) is kept.
    """
    latest: dict[tuple[date, datetime], tuple[int, ListedFile]] = {}
    chunk_start = start
    while chunk_start < end:
        chunk_end = min(chunk_start + CHUNK, end)
        for item in fetch_listing(session, category, chunk_start, chunk_end - timedelta(days=1)):
            if not isinstance(item, dict):
                msg = f"unexpected ADMIE listing entry for {category}: {item!r}"
                raise AdmieError(msg)
            try:
                day = datetime.strptime(item["file_fromdate"], "%d.%m.%Y").date()  # noqa: DTZ007
                local = datetime.strptime(item["file_published"], "%d.%m.%Y %H:%M")  # noqa: DTZ007
                url = str(item["file_path"])
                upload = int(url.rsplit("_", 1)[1].removesuffix(".xlsx"))
            except IndexError, KeyError, TypeError, ValueError:
                msg = f"unexpected ADMIE listing entry for {category}: {item!r}"
                raise AdmieError(msg) from None
            published = local.replace(tzinfo=ATHENS).astimezone(UTC)
            if (day, published) not in latest or upload > latest[day, published][0]:
                latest[day, published] = (upload, ListedFile(url, day, published))
        chunk_start = chunk_end
    return [f for _upload, f in latest.values() if start <= f.day < end]


def fetch_files(
    session: LimitedSession, listed: list[ListedFile]
) -> Iterator[tuple[ListedFile, bytes]]:
    """Download each listed file."""
    for item in listed:
        yield item, bytes(get(session, item.url).content)


def _parse(raw: bytes, item: ListedFile) -> Vintage:
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", message="Workbook contains no default style")
        sheet = pd.read_excel(BytesIO(raw), header=None)
    if sheet.shape[0] == NEW_LAYOUT_ROWS:
        header, values, minutes = sheet.iloc[0, 4:], sheet.iloc[1, 4:], 15
        file_day = datetime.fromisoformat(str(sheet.iloc[1, 3])).date()
    elif sheet.shape[0] == OLD_LAYOUT_ROWS:
        header, values, minutes = sheet.iloc[2, 2:], sheet.iloc[3, 2:], 30
        file_day = datetime.strptime(str(sheet.iloc[1, 2]), "%d/%m/%Y").date()  # noqa: DTZ007
    else:
        msg = f"unexpected sheet with {sheet.shape[0]} rows"
        raise AdmieError(msg)
    if file_day != item.day:
        msg = f"the file holds the day {file_day}, not {item.day}"
        raise AdmieError(msg)
    by_position = pd.Series(
        pd.to_numeric(values, errors="coerce").to_numpy(),
        index=pd.to_numeric(header, errors="coerce").to_numpy(),
    )
    by_position = by_position[by_position.index.notna()]
    # The UTC grid of the delivery day. The position of each slot is its Brussels wall-clock
    # offset from midnight, so spring hours that do not exist are skipped and the autumn hour
    # repeats. A position the file lacks becomes NaN and is dropped, which the coverage check
    # reports as a gap.
    start, end = day_bounds(item.day, MARKET_TZ)
    grid = pd.date_range(start, end, freq=f"{minutes}min", inclusive="left")
    wall = grid.tz_convert(MARKET_TZ).tz_localize(None)
    positions = (wall - pd.Timestamp(item.day)) // pd.Timedelta(minutes=minutes) + 1
    series = pd.Series(by_position.reindex(positions).to_numpy(), index=grid).dropna()
    points = [
        Point(ts.to_pydatetime(), float(v), minutes)
        for ts, v in zip(series.index, series, strict=True)
    ]
    return Vintage(item.day, item.published, points)


def parse_forecast(raw: bytes, item: ListedFile) -> Vintage:
    """Parse one forecast file into points, in UTC.

    Two layouts exist. Up to the delivery day 2025-09-30 a file has 4 rows and 30 minute
    positions (positions in row 3, values in row 4). From 2025-10-01 it has 2 rows and 15 minute
    positions. Positions are numbered from midnight Brussels wall-clock time and a blank
    spacer column splits each header, so the header numbers (not the column index) give the
    time. The one value per wall-clock time of the repeated autumn hour is stored for both
    occurrences. Raises ``AdmieError`` for anything unreadable.
    """
    return _guard(item, lambda: _parse(raw, item))


def _guard[R](item: ListedFile, parse: Callable[[], R]) -> R:
    """Run ``parse`` and turn any failure to read the file into an ``AdmieError`` naming it."""
    try:
        return parse()
    except (AdmieError, ValueError, KeyError, IndexError, zipfile.BadZipFile) as err:
        msg = f"{item.url}: {err}"
        raise AdmieError(msg) from err


def gate_closure(day: date) -> datetime:
    """Return the gate closure for the delivery day ``day`` in UTC (13:00 Athens on D-1)."""
    local = datetime.combine(day - timedelta(days=1), GATE_CLOSURE_TIME, tzinfo=ATHENS)
    return local.astimezone(UTC)


def _forecast_parser(series_id: str) -> Callable[[bytes, ListedFile], dict[str, Vintage]]:
    """Return the parser of a forecast category, which holds the one series ``series_id``."""

    def parse(raw: bytes, item: ListedFile) -> dict[str, Vintage]:
        """Parse a forecast file into its one series."""
        return {series_id: parse_forecast(raw, item)}

    return parse


LOAD_FORECAST_SERIES: Final = "admie.load_forecast"
RES_FORECAST_SERIES: Final = "admie.res_forecast"

# Requirements file (ISP1Requirements). Sections are found by their name in column 0. Each one
# has a header row with the interval labels (HH:MM, then "Total"), then its rows.
RES_FORECAST_SECTION: Final = "RES Forecast"
LOAD_FORECAST_SECTION: Final = "Non-Dispatchable Load Forecast"
# The file's spelling. The section also has a "Non-Dispatcheble Losses" row, which is not used.
LOAD_FORECAST_ROW: Final = "Non-Dispatcheble Load"
MANDATORY_HYDRO_SECTION: Final = "Mandatory Hydro"
COMMISSIONING_SECTION: Final = "Commissioning"
RESERVE_SECTION: Final = "Reserve Requirements"
TOTAL_ROW: Final = "Total System"
TOTAL_COLUMN: Final = "Total"
RESERVE_PRODUCTS: Final = ("FCR", "aFRR", "mFRR")
FIRST_VALUE_COLUMN: Final = 2
RES_ISP_SERIES: Final = "admie.res_forecast_isp"
LOAD_ISP_SERIES: Final = "admie.load_forecast_isp"
MANDATORY_HYDRO_SERIES: Final = "admie.mandatory_hydro"
COMMISSIONING_SERIES: Final = "admie.commissioning"
RESERVE_UP_SERIES: Final = "admie.reserve_up"
RESERVE_DOWN_SERIES: Final = "admie.reserve_down"

# Availability file (ISP1UnitAvailabilities): the unit to fuel map. A unit that is not listed
# fails the file, so a new or renamed plant is noticed.
LIGNITE_SERIES: Final = "admie.available_lignite"
GAS_SERIES: Final = "admie.available_gas"
HYDRO_SERIES: Final = "admie.available_hydro"
_FUEL_UNITS: Final = {
    LIGNITE_SERIES: (
        "AG_DIMITRIOS1 AG_DIMITRIOS2 AG_DIMITRIOS3 AG_DIMITRIOS4 AG_DIMITRIOS5 KARDIA3 KARDIA4 "
        "MEGALOPOLI3 MEGALOPOLI4 AMYNDEO1 AMYNDEO2 MELITI PTOLEMAIDA5"
    ),
    GAS_SERIES: (
        "ALIVERI5 LAVRIO4 LAVRIO5 KOMOTINI MEGALOPOLI_V HERON1 HERON2 HERON3 HERON_CC "
        "ELPEDISON_THESS ELPEDISON_THISVI THESSALONIKI_CC THISVI_CC ALOUMINIO PROTERGIA_CC "
        "KORINTHOS_POWER AG_NIKOLAOS2 KOMOTINI_POWER"
    ),
    HYDRO_SERIES: (
        "KREMASTA KASTRAKI STRATOS1 ILARIONAS POLYFYTO SFIKIA ASOMATA THESAVROS1 THESAVROS2 "
        "THESAVROS3 PLATANOVRYSI POURNARI1 POURNARI2 P_AOOU LADONAS PLASTIRAS EDESSAIOS AGRAS"
    ),
}
FUEL_BY_UNIT: Final = {
    unit: series_id for series_id, units in _FUEL_UNITS.items() for unit in units.split()
}
# A solar aggregator that the files list among the plants (2024-11-01 to 2024-12-20). It is none of
# the three fuels, so its row is left out.
NOT_A_PLANT: Final = frozenset({"DUF_BZ1_01_IR_PV"})


def unit_series_id(unit: str) -> str:
    """Return the series of the available capacity of one unit of ``FUEL_BY_UNIT``."""
    return f"admie.available_unit.{unit.lower()}"


UNIT_SERIES: Final = tuple(unit_series_id(unit) for unit in FUEL_BY_UNIT)
ESTIMATION_HEADER: Final = "Max NetCAP Available Estimation"
# The header of the availability sheet is in its first rows, the units start below it.
AVAILABILITY_HEADER_ROWS: Final = 6


def _read_sheet(raw: bytes) -> tuple[str, pd.DataFrame]:
    """Return the name and the cells of the one sheet of the workbook."""
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", message="Workbook contains no default style")
        sheets: dict[str, pd.DataFrame] = pd.read_excel(BytesIO(raw), sheet_name=None, header=None)
    if len(sheets) != 1:
        msg = f"expected one sheet, found {len(sheets)}"
        raise AdmieError(msg)
    ((name, sheet),) = sheets.items()
    return str(name), sheet


def _check_day(file_day: date, item: ListedFile) -> None:
    """Fail unless the day the file holds is the day it is listed for."""
    if file_day != item.day:
        msg = f"the file holds the day {file_day}, not {item.day}"
        raise AdmieError(msg)


def _numbers(block: pd.DataFrame, rows: list[str], where: str) -> pd.DataFrame:
    """Convert the cells to numbers. A blank or non-numeric cell fails the file."""
    numbers: pd.DataFrame = block.apply(pd.to_numeric, errors="coerce")
    bad = np.argwhere(numbers.isna().to_numpy())
    if len(bad):
        row, column = bad[0]
        msg = f"{where}: {rows[row]} has a blank or non-numeric value at position {column + 1}"
        raise AdmieError(msg)
    return numbers


def _section_start(sheet: pd.DataFrame, section: str) -> int:
    """Return the header row of ``section``, found by its name in column 0."""
    rows = sheet.index[sheet[0] == section]
    if rows.empty:
        msg = f"no section {section!r}"
        raise AdmieError(msg)
    return int(rows[0])


def _check_labels(sheet: pd.DataFrame, start: int, day: date, section: str) -> int:
    """Check the interval columns of the section against the delivery day.

    Returns the number of intervals. The columns up to "Total" must be exactly the intervals of
    the day, in order, labelled with their Brussels wall-clock time.
    """
    header = [str(label) for label in sheet.iloc[start, FIRST_VALUE_COLUMN:]]
    if TOTAL_COLUMN not in header:
        msg = f"section {section!r} has no {TOTAL_COLUMN!r} column"
        raise AdmieError(msg)
    labels = header[: header.index(TOTAL_COLUMN)]
    expected = _grid(day, _minutes(day)).tz_convert(MARKET_TZ).strftime("%H:%M")
    if len(labels) != len(expected):
        msg = f"section {section!r} has {len(labels)} intervals, {day} has {len(expected)}"
        raise AdmieError(msg)
    for position, (found, wanted) in enumerate(zip(labels, expected, strict=True), start=1):
        if found[:5] != wanted:
            msg = f"section {section!r}: column {position} is labelled {found}, expected {wanted}"
            raise AdmieError(msg)
    return len(labels)


def _minutes(day: date) -> int:
    """Return the interval length of the requirements file of ``day``."""
    return 15 if day >= QUARTER_HOUR_START else 30


def _grid(day: date, minutes: int) -> pd.DatetimeIndex:
    """Return the UTC start of every interval of the Brussels delivery day."""
    start, end = day_bounds(day, MARKET_TZ)
    return pd.date_range(start, end, freq=f"{minutes}min", inclusive="left")


def _total_row(sheet: pd.DataFrame, start: int, section: str) -> int:
    """Return the "Total System" row that ends the section whose header row is ``start``.

    The header of the next section repeats the interval labels in the value columns, so meeting
    the first label before a total row means the section has no total row.
    """
    ends = sheet.index[(sheet[0] == TOTAL_ROW) & (sheet.index > start)]
    first_label = sheet.iat[start, FIRST_VALUE_COLUMN]
    if (
        ends.empty
        or (sheet.iloc[start + 1 : int(ends[0]), FIRST_VALUE_COLUMN] == first_label).any()
    ):
        msg = f"section {section!r} has no {TOTAL_ROW!r} row"
        raise AdmieError(msg)
    return int(ends[0])


def _unit_sums(sheet: pd.DataFrame, section: str, day: date) -> npt.NDArray[np.float64]:
    """Return, per interval, the sum of the unit rows of a section that ends at "Total System".

    A row with neither a unit name nor values is blank and skipped. Some files hold one row of
    zeros with no unit name for an empty section.
    """
    start = _section_start(sheet, section)
    count = _check_labels(sheet, start, day, section)
    end = _total_row(sheet, start, section)
    rows = sheet.iloc[start + 1 : end, : FIRST_VALUE_COLUMN + count]
    values = rows.iloc[:, FIRST_VALUE_COLUMN:]
    rows = rows[rows[1].notna() | values.notna().any(axis=1)]
    values = rows.iloc[:, FIRST_VALUE_COLUMN:]
    units = [str(unit) if pd.notna(unit) else "a row with no unit name" for unit in rows[1]]
    numbers = _numbers(values, units, f"section {section!r}")
    return numbers.sum(axis=0).to_numpy(dtype=float)


def _named_row(sheet: pd.DataFrame, section: str, name: str, day: date) -> npt.NDArray[np.float64]:
    """Return, per interval, the row ``name`` of a section that ends at "Total System"."""
    start = _section_start(sheet, section)
    count = _check_labels(sheet, start, day, section)
    rows = sheet.iloc[start + 1 : _total_row(sheet, start, section)]
    rows = rows[rows[0] == name]
    if rows.empty:
        msg = f"section {section!r} has no {name!r} row"
        raise AdmieError(msg)
    values = rows.iloc[:1, FIRST_VALUE_COLUMN : FIRST_VALUE_COLUMN + count]
    numbers = _numbers(values, [name], f"section {section!r}")
    return numbers.iloc[0].to_numpy(dtype=float)


def _reserve_sums(
    sheet: pd.DataFrame, day: date
) -> tuple[npt.NDArray[np.float64], npt.NDArray[np.float64]]:
    """Return the upward and downward reserve per interval: FCR + aFRR + mFRR of each."""
    start = _section_start(sheet, RESERVE_SECTION)
    count = _check_labels(sheet, start, day, RESERVE_SECTION)
    found: dict[tuple[str, str], npt.NDArray[np.float64]] = {}
    direction = ""
    for row in range(start + 1, len(sheet)):
        if sheet.iat[row, 0] in ("Up", "Down"):
            direction = str(sheet.iat[row, 0])
        product = sheet.iat[row, 1]
        if product in RESERVE_PRODUCTS and direction:
            cells = sheet.iloc[[row], FIRST_VALUE_COLUMN : FIRST_VALUE_COLUMN + count]
            numbers = _numbers(cells, [f"{direction} {product}"], f"section {RESERVE_SECTION!r}")
            found[direction, str(product)] = numbers.to_numpy(dtype=float)[0]
    for direction in ("Up", "Down"):
        for product in RESERVE_PRODUCTS:
            if (direction, product) not in found:
                msg = f"section {RESERVE_SECTION!r} has no {direction} {product} row"
                raise AdmieError(msg)
    up = np.sum([found["Up", product] for product in RESERVE_PRODUCTS], axis=0)
    down = np.sum([found["Down", product] for product in RESERVE_PRODUCTS], axis=0)
    return up, down


def parse_requirements(raw: bytes, item: ListedFile) -> dict[str, Vintage]:
    """Parse an ISP requirements file into the forecasts, mandatory hydro, commissioning, reserves.

    The sheet is named ``<YYYYMMDD>_ISP1`` after the delivery day. Intervals are 30 minutes up to
    the delivery day 2025-09-30 and 15 minutes from 2025-10-01, one column each, so a spring day
    has 46 or 92 columns and an autumn day 50 or 100 (the repeated hour has its own columns).
    The unit rows of "Mandatory Hydro" and "Commissioning" are summed (commissioning batteries
    can be negative), the reserves are FCR + aFRR + mFRR of the "Up" and "Down" rows. The RES
    forecast is the sum of the unit rows of "RES Forecast" (its "Total System" row), the load
    forecast the row "Non-Dispatcheble Load" without the losses. Raises
    ``AdmieError`` for a wrong day, a missing section, a column count or label that does not
    match the delivery day, or a blank or non-numeric value.
    """

    def parse() -> dict[str, Vintage]:
        """Read the sheet."""
        name, sheet = _read_sheet(raw)
        _check_day(date.fromisoformat(name[:8]), item)
        minutes = _minutes(item.day)
        grid = _grid(item.day, minutes)
        up, down = _reserve_sums(sheet, item.day)
        sums = {
            RES_ISP_SERIES: _unit_sums(sheet, RES_FORECAST_SECTION, item.day),
            LOAD_ISP_SERIES: _named_row(sheet, LOAD_FORECAST_SECTION, LOAD_FORECAST_ROW, item.day),
            MANDATORY_HYDRO_SERIES: _unit_sums(sheet, MANDATORY_HYDRO_SECTION, item.day),
            COMMISSIONING_SERIES: _unit_sums(sheet, COMMISSIONING_SECTION, item.day),
            RESERVE_UP_SERIES: up,
            RESERVE_DOWN_SERIES: down,
        }
        return {
            series_id: Vintage(
                item.day,
                item.published,
                [
                    Point(ts.to_pydatetime(), float(v), minutes)
                    for ts, v in zip(grid, sums_, strict=True)
                ],
            )
            for series_id, sums_ in sums.items()
        }

    return _guard(item, parse)


def _availability_layout(sheet: pd.DataFrame) -> tuple[date, int, int]:
    """Return the day, the column of the estimate and the first unit row of the sheet.

    The estimate column is headed "Max NetCAP Available Estimation" with "for DD/MM/YYYY" below.
    """
    header = sheet.iloc[:AVAILABILITY_HEADER_ROWS]
    cells = [(r, c) for r, c in np.argwhere(header.eq(ESTIMATION_HEADER).to_numpy())]
    if not cells:
        msg = f"no column {ESTIMATION_HEADER!r}"
        raise AdmieError(msg)
    row, column = int(cells[0][0]), int(cells[0][1])
    text = str(sheet.iat[row + 1, column]).strip()
    if not text.startswith("for "):
        msg = f"the header under {ESTIMATION_HEADER!r} is {text!r}, not 'for DD/MM/YYYY'"
        raise AdmieError(msg)
    day = datetime.strptime(text.removeprefix("for "), "%d/%m/%Y").date()  # noqa: DTZ007
    numbered = pd.to_numeric(sheet[0], errors="coerce").notna().to_numpy()
    if not numbered.any():
        msg = "no unit rows"
        raise AdmieError(msg)
    return day, column, int(numbered.argmax())


def parse_availability(raw: bytes, item: ListedFile) -> dict[str, Vintage]:
    """Parse a unit availability file into the available capacity per fuel and per unit.

    The value is the column "Max NetCAP Available Estimation for <day>", one value for the whole
    delivery day. It is stored for every unit of the file (``unit_series_id``) and summed over the
    units of each fuel (``FUEL_BY_UNIT``). A unit that the file does not list has no value.
    The rows of ``NOT_A_PLANT`` are left out.
    Raises ``AdmieError`` for a wrong day, a unit that is not in the map, or a blank or
    non-numeric value.
    """

    def parse() -> dict[str, Vintage]:
        """Read the sheet."""
        _name, sheet = _read_sheet(raw)
        day, column, first = _availability_layout(sheet)
        _check_day(day, item)
        rows = sheet.iloc[first:]
        rows = rows[rows[1].notna() | rows[column].notna()]
        rows = rows[~rows[1].astype("string").str.strip().isin(NOT_A_PLANT)]
        units = [str(unit).strip() for unit in rows[1]]
        unknown = [unit for unit in units if unit not in FUEL_BY_UNIT]
        if unknown:
            msg = f"unknown unit {unknown[0]!r}, it has no fuel in FUEL_BY_UNIT"
            raise AdmieError(msg)
        megawatts = _numbers(rows[[column]], units, "availability")[column]
        totals = dict.fromkeys(_FUEL_UNITS, 0.0)
        by_unit: dict[str, float] = {}
        for unit, value in zip(units, megawatts, strict=True):
            totals[FUEL_BY_UNIT[unit]] += float(value)
            series_id = unit_series_id(unit)
            by_unit[series_id] = by_unit.get(series_id, 0.0) + float(value)
        return {
            series_id: Vintage(item.day, item.published, [daily_point(item.day, megawatt)])
            for series_id, megawatt in (totals | by_unit).items()
        }

    return _guard(item, parse)


@dataclass(frozen=True)
class Category:
    """What a file category holds: its series, its parser and whether the gate limits it."""

    series_ids: tuple[str, ...]
    parse: Callable[[bytes, ListedFile], dict[str, Vintage]]
    # Only the versions published before the gate closure are used (the forecasts keep all).
    before_gate: bool
    # A file is stored if any of these series has it; by default the first of ``series_ids``.
    # The series of a file are written together, so one that every file holds tells.
    stored_by: tuple[str, ...] = ()


# File category to its series and parser.
CATEGORIES: Final = {
    "ISP1DayAheadLoadForecast": Category(
        (LOAD_FORECAST_SERIES,), _forecast_parser(LOAD_FORECAST_SERIES), before_gate=False
    ),
    "ISP1DayAheadRESForecast": Category(
        (RES_FORECAST_SERIES,), _forecast_parser(RES_FORECAST_SERIES), before_gate=False
    ),
    # The first series, or those of ``stored_by``, tell which files are stored (``ingest_admie``).
    # A series added to a loaded category goes there, so a rerun fetches every file once more and
    # writes the new series. The other series of the file are already stored and insert nothing.
    "ISP1Requirements": Category(
        (
            RES_ISP_SERIES,
            LOAD_ISP_SERIES,
            MANDATORY_HYDRO_SERIES,
            COMMISSIONING_SERIES,
            RESERVE_UP_SERIES,
            RESERVE_DOWN_SERIES,
        ),
        parse_requirements,
        before_gate=True,
    ),
    # A file holds only some units, so any unit series tells that it is stored.
    "ISP1UnitAvailabilities": Category(
        (LIGNITE_SERIES, GAS_SERIES, HYDRO_SERIES, *UNIT_SERIES),
        parse_availability,
        before_gate=True,
        stored_by=UNIT_SERIES,
    ),
}
