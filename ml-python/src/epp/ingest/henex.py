"""HEnEx day-ahead market results: the Greek day-ahead clearing price (MCP).

Data by HEnEx (https://www.enexgroup.gr/). Past years come as one zip each from the archive
page, the current year as one file per day from the daily publications page. Every file
(including corrections such as ``_v02``) is its own vintage, timed by its ``PUB_TIME``.
"""

import logging
import re
import warnings
import zipfile
from collections.abc import Iterator
from datetime import UTC, date
from io import BytesIO
from pathlib import Path
from typing import Final
from urllib.parse import urljoin

import pandas as pd
import requests
from bs4 import BeautifulSoup

from epp.errors import EppError
from epp.ingest.web import get
from epp.timegrid import MARKET_TZ, Point, Vintage, days_between

logger = logging.getLogger(__name__)

SERIES_ID: Final = "henex.day_ahead_price"
BASE_URL: Final = "https://www.enexgroup.gr"
DAILY_PAGE: Final = f"{BASE_URL}/web/guest/markets-publications-el-day-ahead-market"
ARCHIVE_PAGE: Final = f"{BASE_URL}/el/dam-idm-archive"
# The asset publisher on the daily page that lists the results files, 7 days per page.
RESULTS_PORTLET: Final = (
    "com_liferay_asset_publisher_web_portlet_AssetPublisherPortlet_INSTANCE_6eBaUXF5VIb7"
)
_DAILY_NAME: Final = re.compile(r"^(\d{8})_EL-DAM_Results_EN_v\d+$")
_DAILY_FILE: Final = re.compile(r"^(\d{8})_EL-DAM_Results_EN_v\d+\.xlsx$")
_YEARLY_NAME: Final = re.compile(r"^(\d{4})_EL-DAM[\w-]*_Results$")
# Rows of border assets can carry the neighbouring zone's price, so only the domestic rows
# (demand and supply in the Greek zone) define the Greek price.
DOMESTIC_ASSETS: Final = ("LOAD", "SUPPLY")
_COLUMNS: Final = ["ASSET_DESCR", "DELIVERY_MTU", "DELIVERY_DURATION", "SORT", "MCP", "PUB_TIME"]


class HenexError(EppError):
    """A HEnEx page or file could not be used."""


def _links(html: str) -> dict[str, str]:
    """Map the text of every document download link on a page to its absolute URL."""
    soup = BeautifulSoup(html, "html.parser")
    return {
        a.get_text(strip=True): urljoin(BASE_URL, str(a["href"]))
        for a in soup.find_all("a", href=True)
        if "get_file" in str(a["href"])
    }


def _daily_links(session: requests.Session, start: date) -> dict[str, str]:
    """Page through the daily publications, newest first, down to the day ``start``.

    Returns the URL of every results file by its name (``YYYYMMDD_EL-DAM_Results_EN_v01``).
    """
    found: dict[str, str] = {}
    page = 1
    while True:
        params: dict[str, str | int] = {
            "p_p_id": RESULTS_PORTLET,
            "p_p_lifecycle": "0",
            "p_p_state": "normal",
            "p_p_mode": "view",
            "p_r_p_resetCur": "false",
            f"_{RESULTS_PORTLET}_cur": page,
        }
        links = _links(get(session, DAILY_PAGE, params).text)
        days: list[date] = []
        for text, url in links.items():
            match = _DAILY_NAME.match(text)
            if match and text not in found:
                found[text] = url
                days.append(date.fromisoformat(match.group(1)))
        if not days and page == 1:
            msg = f"no results files on {DAILY_PAGE}; the page layout may have changed"
            raise HenexError(msg)
        # A page with no new file means the pages ran out.
        if not days or min(days) < start:
            return found
        page += 1


def _yearly_links(session: requests.Session) -> dict[int, tuple[str, str]]:
    """Map each year with an archive zip to the zip's name and URL."""
    links = _links(get(session, ARCHIVE_PAGE).text)
    return {
        int(match.group(1)): (text, url)
        for text, url in links.items()
        if (match := _YEARLY_NAME.match(text))
    }


def _download_zip(session: requests.Session, name: str, url: str, data_dir: Path) -> Path:
    """Return the cached archive ``data_dir/henex/<name>.zip``, downloading it once."""
    path = data_dir / "henex" / f"{name}.zip"
    if path.exists():
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    logger.info("downloading %s", name)
    content = get(session, url).content
    if not zipfile.is_zipfile(BytesIO(content)):
        msg = f"the answer for {name} is not a zip file"
        raise HenexError(msg)
    partial = path.with_suffix(".part")
    partial.write_bytes(content)
    partial.replace(path)
    return path


def _zip_members(archive: zipfile.ZipFile, days: set[date]) -> Iterator[tuple[str, bytes]]:
    """Yield the results files of the wanted days. The 2021 archive nests its DAM files."""
    for info in archive.infolist():
        name = Path(info.filename).name
        if name.endswith("_EL-DAM_Results.zip"):
            with zipfile.ZipFile(BytesIO(archive.read(info))) as inner:
                yield from _zip_members(inner, days)
        elif (match := _DAILY_FILE.match(name)) and date.fromisoformat(match.group(1)) in days:
            yield name, archive.read(info)


def fetch_results(
    session: requests.Session, start: date, end: date, data_dir: Path
) -> Iterator[tuple[str, bytes]]:
    """Yield the file name and raw content of the results files for ``[start, end)``.

    Days of a year that has an archive zip come from it. Every day the archives lack comes from
    the daily page. Days with no file at all are not reported here; the caller compares.
    """
    days = set(days_between(start, end))
    yearly = _yearly_links(session)
    seen: set[date] = set()
    for year in sorted({d.year for d in days} & yearly.keys()):
        path = _download_zip(session, *yearly[year], data_dir)
        try:
            with zipfile.ZipFile(path) as archive:
                for name, raw in _zip_members(archive, days):
                    seen.add(date.fromisoformat(name[:8]))
                    yield name, raw
        except zipfile.BadZipFile as err:
            msg = f"{path} is not a valid zip file"
            raise HenexError(msg) from err
    recent = days - seen
    if recent:
        for name, url in sorted(_daily_links(session, min(recent)).items()):
            day = date.fromisoformat(name[:8])
            if day in recent:
                seen.add(day)
                yield f"{name}.xlsx", get(session, url).content


def _parse(raw: bytes) -> Vintage:
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", message="Workbook contains no default style")
        frame = pd.read_excel(BytesIO(raw), usecols=_COLUMNS)
    domestic = frame[frame["ASSET_DESCR"].isin(DOMESTIC_ASSETS)]
    slots = domestic.drop_duplicates(["SORT", "DELIVERY_MTU", "MCP"]).set_index("SORT")
    slots = slots.sort_index()
    pub_times = frame["PUB_TIME"].unique()
    if slots.empty or len(pub_times) != 1 or slots["DELIVERY_DURATION"].nunique() != 1:
        msg = "no domestic rows, or several publication times or durations"
        raise HenexError(msg)
    if not slots.index.is_unique:
        msg = "domestic rows of one market time unit disagree on the price"
        raise HenexError(msg)
    wall = pd.to_datetime(slots["DELIVERY_MTU"])
    ts = wall.dt.tz_localize(MARKET_TZ, ambiguous=(~wall.duplicated()).to_numpy())
    minutes = int(slots["DELIVERY_DURATION"].iloc[0])
    points = [
        Point(stamp.to_pydatetime(), float(price), minutes)
        for stamp, price in zip(ts.dt.tz_convert(UTC), slots["MCP"], strict=True)
    ]
    issued_at = pd.Timestamp(pub_times[0]).tz_localize(MARKET_TZ).to_pydatetime().astimezone(UTC)
    return Vintage(ts.iloc[0].date(), issued_at, points)


def parse_results(raw: bytes, name: str) -> Vintage:
    """Parse the results file ``name`` into the price per market time unit.

    ``DELIVERY_MTU`` and ``PUB_TIME`` are Brussels wall-clock times. On the autumn DST day
    one label appears twice; ``SORT`` numbers the intervals in order, so the lower ``SORT``
    is the first (summer time) occurrence. Raises ``HenexError`` for anything unreadable, or
    if the file holds another day than its name says.
    """
    try:
        vintage = _parse(raw)
    except (HenexError, ValueError, KeyError, IndexError, zipfile.BadZipFile) as err:
        msg = f"{name}: {err}"
        raise HenexError(msg) from err
    if vintage.day != date.fromisoformat(name[:8]):
        msg = f"{name} holds the day {vintage.day}"
        raise HenexError(msg)
    return vintage
