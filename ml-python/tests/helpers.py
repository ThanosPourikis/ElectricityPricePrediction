"""Shared test helpers."""

import itertools
import json
import warnings
from collections.abc import Mapping, Sequence
from datetime import date, datetime, timedelta, tzinfo
from io import BytesIO
from pathlib import Path
from typing import Self, cast, override

import pandas as pd
import pytest
import responses
from requests import PreparedRequest
from responses import matchers

from epp.backtest import run as backtest_run
from epp.ingest import admie
from epp.store.observations import Connection

TESTS_DIR = Path(__file__).resolve().parent
FIXTURES = TESTS_DIR / "fixtures"
HENEX = FIXTURES / "henex"
ADMIE = FIXTURES / "admie"
OPENMETEO = FIXTURES / "openmeteo"
REPO_ROOT = TESTS_DIR.parent.parent
FORECAST_CATEGORIES = ("ISP1DayAheadLoadForecast", "ISP1DayAheadRESForecast")
# For code that is handed a connection and never queries it.
NO_CONNECTION = cast("Connection", None)  # ty: ignore[disjoint-cast]


_HOURS_AHEAD = itertools.count(1)


# The new value of each (row, column) cell of a workbook, None for a blank one.
Cells = Mapping[tuple[int, int], str | float | None]


def advancing_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make every ``datetime.now`` of ``run_backtest`` an hour later than the one before.

    The report folder of a run is named by the second it starts, so two runs need different
    seconds. This gives them that without waiting.
    """
    real = datetime

    class Later(datetime):
        @classmethod
        @override
        def now(cls, tz: tzinfo | None = None) -> Self:
            later = real.now(tz) + timedelta(hours=next(_HOURS_AHEAD))
            return cls.fromtimestamp(later.timestamp(), tz)

    monkeypatch.setattr(backtest_run, "datetime", Later)


def query_params(request: PreparedRequest) -> dict[str, str]:
    """Return the query parameters of a request that ``responses`` recorded."""
    # responses adds the attribute to the request it records.
    return cast("dict[str, str]", request.params)  # ty: ignore[missing-attribute]


def henex_file(day: str) -> bytes:
    """Return the recorded HEnEx results file of ``day`` (``YYYYMMDD``)."""
    return (HENEX / f"{day}_EL-DAM_Results_EN_v01.xlsx").read_bytes()


def admie_listing(category: str, day: str) -> list[dict[str, str]]:
    """Return the recorded ADMIE listing of ``category`` for ``day`` (``YYYYMMDD``)."""
    text = (ADMIE / f"listing_{category}_{day}.json").read_text(encoding="utf-8")
    return cast("list[dict[str, str]]", json.loads(text))


def mock_admie_day(mock: responses.RequestsMock, day: str) -> None:
    """Serve the recorded listings and files of one delivery day."""
    for category in FORECAST_CATEGORIES:
        listing = admie_listing(category, day)
        matcher = matchers.query_param_matcher({"FileCategory": category}, strict_match=False)
        mock.add(responses.GET, admie.LIST_URL, json=listing, match=[matcher])
        for item in listing:
            name = item["file_path"].rsplit("/", 1)[-1]
            mock.add(responses.GET, item["file_path"], body=(ADMIE / name).read_bytes())


def henex_workbook(
    rows: list[tuple[str, int, float]],
    duration: int = 60,
    trades: Sequence[tuple[str, str, str, int, float]] = (),
    day: str = "2025-09-30",
) -> bytes:
    """Build a small results file of the delivery day ``day``.

    ``rows`` are ``(asset, hour, MCP)``. Each gets a plausible side and classification (LOAD is
    Buy and HV, every other asset is Sell, SUPPLY is Lignite) and 10 MW. ``trades`` are more rows
    ``(side, asset, classification, hour, MW)`` at the price 50.
    """
    full = [
        (
            "Buy" if asset == "LOAD" else "Sell",
            asset,
            "HV" if asset == "LOAD" else "Lignite" if asset == "SUPPLY" else "Imports",
            hour,
            10.0,
            mcp,
        )
        for asset, hour, mcp in rows
    ]
    full += [(side, asset, cls, hour, mw, 50.0) for side, asset, cls, hour, mw in trades]
    frame = pd.DataFrame(
        {
            "SIDE_DESCR": [row[0] for row in full],
            "ASSET_DESCR": [row[1] for row in full],
            "CLASSIFICATION": [row[2] or None for row in full],
            "DELIVERY_MTU": [f"{day} {row[3]:02d}:00:00" for row in full],
            "DELIVERY_DURATION": duration,
            "SORT": [row[3] + 1 for row in full],
            "MCP": [row[5] for row in full],
            "TOTAL_TRADES": [row[4] for row in full],
            "PUB_TIME": f"{day} 14:23:36",
        }
    )
    buffer = BytesIO()
    frame.to_excel(buffer, index=False)
    return buffer.getvalue()


def admie_workbook(day: date, missing: int | None = None) -> bytes:
    """Build a file in the layout from 2025-10-01: 96 positions with a spacer after 28.

    The value of position ``missing`` is left blank.
    """
    positions = [*range(1, 29), None, *range(29, 97)]
    header: list[object] = ["", "", "", "", *positions]
    row: list[object] = ["load", "", "", pd.Timestamp(day)]
    row += [None if p is None or p == missing else 3000.0 + p for p in positions]
    buffer = BytesIO()
    pd.DataFrame([header, row]).to_excel(buffer, index=False, header=False)
    return buffer.getvalue()


def admie_entry(category: str, day: date, upload: int, published: str) -> dict[str, str]:
    """Return a listing entry as ADMIE serves it. ``published`` is ``DD.MM.YYYY HH:MM`` Athens."""
    name = f"{day:%Y%m%d}_{category}_{upload:02d}.xlsx"
    return {
        "file_path": f"https://www.admie.gr/files/{name}",
        "file_fromdate": f"{day:%d.%m.%Y}",
        "file_published": published,
    }


def mock_admie_files(
    mock: responses.RequestsMock, category: str, entries: list[dict[str, str]], raw: bytes
) -> None:
    """Serve a listing of ``category`` and, for each entry, the file ``raw``."""
    matcher = matchers.query_param_matcher({"FileCategory": category}, strict_match=False)
    mock.add(responses.GET, admie.LIST_URL, json=entries, match=[matcher])
    for entry in entries:
        mock.add(responses.GET, entry["file_path"], body=raw)


def edited(raw: bytes, cells: Cells) -> bytes:
    """Return the workbook with the given ``(row, column)`` cells (0-based) set to new values.

    The sheet name and the other cells are kept. ``None`` blanks a cell.
    """
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", message="Workbook contains no default style")
        ((name, sheet),) = pd.read_excel(BytesIO(raw), sheet_name=None, header=None).items()
    sheet = sheet.astype(object)
    for (row, column), value in cells.items():
        sheet.iat[row, column] = value
    buffer = BytesIO()
    sheet.to_excel(buffer, sheet_name=str(name), index=False, header=False)
    return buffer.getvalue()
