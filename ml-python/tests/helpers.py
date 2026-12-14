"""Shared test helpers."""

import json
from datetime import date
from io import BytesIO
from pathlib import Path
from typing import Any

import pandas as pd
import responses
from responses import matchers

from epp.ingest import admie

TESTS_DIR = Path(__file__).resolve().parent
FIXTURES = TESTS_DIR / "fixtures"
HENEX = FIXTURES / "henex"
ADMIE = FIXTURES / "admie"
OPENMETEO = FIXTURES / "openmeteo"
REPO_ROOT = TESTS_DIR.parent.parent


def henex_file(day: str) -> bytes:
    """Return the recorded HEnEx results file of ``day`` (``YYYYMMDD``)."""
    return (HENEX / f"{day}_EL-DAM_Results_EN_v01.xlsx").read_bytes()


def admie_listing(category: str, day: str) -> list[dict[str, str]]:
    """Return the recorded ADMIE listing of ``category`` for ``day`` (``YYYYMMDD``)."""
    listing: list[dict[str, str]] = json.loads(
        (ADMIE / f"listing_{category}_{day}.json").read_text(encoding="utf-8")
    )
    return listing


def mock_admie_day(mock: responses.RequestsMock, day: str) -> None:
    """Serve the recorded listings and files of one delivery day."""
    for category in admie.CATEGORIES:
        listing = admie_listing(category, day)
        matcher = matchers.query_param_matcher({"FileCategory": category}, strict_match=False)
        mock.add(responses.GET, admie.LIST_URL, json=listing, match=[matcher])
        for item in listing:
            name = item["file_path"].rsplit("/", 1)[-1]
            mock.add(responses.GET, item["file_path"], body=(ADMIE / name).read_bytes())


def henex_workbook(rows: list[tuple[str, int, float]], duration: int = 60) -> bytes:
    """Build a small results file from ``(asset, hour of 2025-09-30, MCP)`` rows."""
    frame = pd.DataFrame(
        {
            "ASSET_DESCR": [asset for asset, _hour, _mcp in rows],
            "DELIVERY_MTU": [f"2025-09-30 {hour:02d}:00:00" for _asset, hour, _mcp in rows],
            "DELIVERY_DURATION": duration,
            "SORT": [hour + 1 for _asset, hour, _mcp in rows],
            "MCP": [mcp for _asset, _hour, mcp in rows],
            "PUB_TIME": "2025-09-30 14:23:36",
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
    header: list[Any] = ["", "", "", "", *positions]
    row: list[Any] = ["load", "", "", pd.Timestamp(day)]
    row += [None if p is None or p == missing else 3000.0 + p for p in positions]
    buffer = BytesIO()
    pd.DataFrame([header, row]).to_excel(buffer, index=False, header=False)
    return buffer.getvalue()
