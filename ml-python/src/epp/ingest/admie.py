"""ADMIE (IPTO) day-ahead load and RES forecasts, every published version.

Data by ADMIE / IPTO (https://www.admie.gr/). Each listed file is one forecast version for one
delivery day; ``file_published`` (Athens time) is when it came out.
"""

import logging
import warnings
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from io import BytesIO
from time import sleep
from typing import Any, Final
from zoneinfo import ZoneInfo

import pandas as pd
import requests

from epp.errors import EppError
from epp.ingest.web import get
from epp.timegrid import MARKET_TZ, Point, Vintage, day_bounds

logger = logging.getLogger(__name__)

LIST_URL: Final = "https://www.admie.gr/getOperationMarketFilewRange"
# File category to series id.
CATEGORIES: Final = {
    "ISP1DayAheadLoadForecast": "admie.load_forecast",
    "ISP1DayAheadRESForecast": "admie.res_forecast",
}
ATHENS: Final = ZoneInfo("Europe/Athens")
# Rows in a sheet of the layout from 2025-10-01 (15 minutes) and of the older one (30 minutes).
NEW_LAYOUT_ROWS: Final = 2
OLD_LAYOUT_ROWS: Final = 4
# The listing accepts about two years per request; a year is safe.
CHUNK: Final = timedelta(days=365)
# The listing sometimes answers an HTML page with HTTP 200; the same request works moments later.
LISTING_ATTEMPTS: Final = 5
LISTING_DELAY_SECONDS: Final = 3.0
# The site's firewall blocks the client for a while after a burst of requests, so downloads
# are paced.
DOWNLOAD_PAUSE_SECONDS: Final = 0.5


class AdmieError(EppError):
    """An ADMIE listing or file could not be used."""


@dataclass(frozen=True)
class ListedFile:
    """One entry of the file listing."""

    url: str
    day: date
    published: datetime


def fetch_listing(session: requests.Session, category: str, start: date, end: date) -> list[Any]:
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
            sleep(LISTING_DELAY_SECONDS)
            continue
        if not isinstance(body, list):
            msg = f"ADMIE listing for {category} is not a list"
            raise AdmieError(msg)
        return body
    msg = f"ADMIE answered {LISTING_ATTEMPTS} times without JSON for {category} {start} to {end}"
    raise AdmieError(msg)


def list_files(
    session: requests.Session, category: str, start: date, end: date
) -> list[ListedFile]:
    """List the versions published for the delivery days ``[start, end)``.

    ``file_published`` has minute resolution and is part of the stored key, so of several uploads
    published in the same minute only the last one (highest ``_NN`` in the name) is kept.
    """
    latest: dict[tuple[date, datetime], tuple[int, ListedFile]] = {}
    chunk_start = start
    while chunk_start < end:
        chunk_end = min(chunk_start + CHUNK, end)
        for item in fetch_listing(session, category, chunk_start, chunk_end - timedelta(days=1)):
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
    session: requests.Session, listed: list[ListedFile]
) -> Iterator[tuple[ListedFile, bytes]]:
    """Download each listed file, one every ``DOWNLOAD_PAUSE_SECONDS``."""
    for item in listed:
        sleep(DOWNLOAD_PAUSE_SECONDS)
        yield item, get(session, item.url).content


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
    try:
        return _parse(raw, item)
    except (AdmieError, ValueError, KeyError, IndexError, zipfile.BadZipFile) as err:
        msg = f"{item.url}: {err}"
        raise AdmieError(msg) from err
