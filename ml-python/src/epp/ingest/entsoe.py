"""ENTSO-E Transparency Platform: a small client and a parser for its XML documents.

The parser takes the raw document and returns points at the document's own resolution. It
works on local element names, because the namespace URI differs per document type.
"""

import logging
import math
import time
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime, timedelta
from typing import Final
from xml.etree.ElementTree import Element

import defusedxml.ElementTree as DefusedET
import httpx
from defusedxml.common import DefusedXmlException
from pydantic import SecretStr

from epp.errors import EppError
from epp.ingest.http import Fetcher
from epp.timegrid import MARKET_TZ, Point, day_bounds

logger = logging.getLogger(__name__)

BASE_URL: Final = "https://web-api.tp.entsoe.eu/api"
GREEK_ZONE: Final = "10YGR-HTSO-----Y"
MAX_REQUESTS_PER_SECOND: Final = 4.0
PERIOD_FORMAT: Final = "%Y%m%d%H%M"
NO_DATA_TEXT: Final = "no matching data found"

PRICE_SERIES: Final = "entsoe.day_ahead_price"
LOAD_SERIES: Final = "entsoe.load_forecast_day_ahead"
SOLAR_SERIES: Final = "entsoe.solar_forecast_day_ahead"
WIND_ONSHORE_SERIES: Final = "entsoe.wind_onshore_forecast_day_ahead"

# Fixed query parameters per series. periodStart, periodEnd and the token are added per request.
QUERIES: Final[dict[str, dict[str, str]]] = {
    PRICE_SERIES: {"documentType": "A44", "in_Domain": GREEK_ZONE, "out_Domain": GREEK_ZONE},
    LOAD_SERIES: {
        "documentType": "A65",
        "processType": "A01",
        "outBiddingZone_Domain": GREEK_ZONE,
    },
    SOLAR_SERIES: {
        "documentType": "A69",
        "processType": "A01",
        "in_Domain": GREEK_ZONE,
        "psrType": "B16",
    },
    WIND_ONSHORE_SERIES: {
        "documentType": "A69",
        "processType": "A01",
        "in_Domain": GREEK_ZONE,
        "psrType": "B19",
    },
}

_RESOLUTION_MINUTES: Final = {"PT15M": 15, "PT30M": 30, "PT60M": 60}
_VALUE_TAGS: Final = ("price.amount", "quantity")


class EntsoeError(EppError):
    """An ENTSO-E response could not be used."""


class NoDataError(EntsoeError):
    """ENTSO-E answered that it holds no data for the query."""

    def __init__(self, query: str) -> None:
        super().__init__(f"ENTSO-E has no matching data for {query}")
        self.query = query


class ParseError(EntsoeError):
    """An ENTSO-E document does not have the expected structure."""


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _children(element: Element, name: str) -> Iterator[Element]:
    return (child for child in element if _local(child.tag) == name)


def _child(element: Element, name: str) -> Element:
    for child in _children(element, name):
        return child
    msg = f"<{_local(element.tag)}> has no <{name}>"
    raise ParseError(msg)


def _text(element: Element, name: str) -> str:
    text = _child(element, name).text
    if text is None or not text.strip():
        msg = f"<{name}> is empty"
        raise ParseError(msg)
    return text.strip()


def _utc(text: str) -> datetime:
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        msg = f"invalid timestamp {text!r}"
        raise ParseError(msg) from None
    if moment.tzinfo is None:
        msg = f"timestamp {text!r} has no UTC marker"
        raise ParseError(msg)
    return moment.astimezone(UTC)


def _is_market_midnight(moment: datetime) -> bool:
    local = moment.astimezone(MARKET_TZ)
    return (local.hour, local.minute, local.second, local.microsecond) == (0, 0, 0, 0)


def _number(text: str, what: str) -> float:
    try:
        number = float(text)
    except ValueError:
        msg = f"{what} {text!r} is not a number"
        raise ParseError(msg) from None
    if not math.isfinite(number):
        msg = f"{what} {text!r} is not finite"
        raise ParseError(msg)
    return number


def _parse_period(period: Element, query: str) -> list[Point]:
    interval = _child(period, "timeInterval")
    start = _utc(_text(interval, "start"))
    end = _utc(_text(interval, "end"))
    if not (_is_market_midnight(start) and _is_market_midnight(end)):
        logger.warning(
            "%s: the period %s to %s does not start and end at Brussels midnight, but the "
            "availability rule assumes Brussels days",
            query,
            start.isoformat(),
            end.isoformat(),
        )
    resolution = _text(period, "resolution")
    if resolution not in _RESOLUTION_MINUTES:
        msg = f"unsupported resolution {resolution!r}"
        raise ParseError(msg)
    minutes = _RESOLUTION_MINUTES[resolution]
    step = timedelta(minutes=minutes)
    count, remainder = divmod(end - start, step)
    if remainder or count <= 0:
        msg = (
            f"period {start.isoformat()} to {end.isoformat()} is not a whole number of {resolution}"
        )
        raise ParseError(msg)

    values: dict[int, float] = {}
    for point in _children(period, "Point"):
        position_text = _text(point, "position")
        try:
            position = int(position_text)
        except ValueError:
            msg = f"point position {position_text!r} is not an integer"
            raise ParseError(msg) from None
        if position in values:
            msg = f"point position {position} is repeated"
            raise ParseError(msg)
        value_element = next(
            (c for c in point if _local(c.tag) in _VALUE_TAGS),
            None,
        )
        if value_element is None or value_element.text is None:
            msg = f"point {position} has no value"
            raise ParseError(msg)
        if not 1 <= position <= count:
            msg = f"point position {position} is outside 1 to {count}"
            raise ParseError(msg)
        values[position] = _number(value_element.text, f"point {position} value")

    if 1 not in values:
        msg = "the first position is missing, there is no value to repeat"
        raise ParseError(msg)
    points: list[Point] = []
    current = values[1]
    for position in range(1, count + 1):
        # A missing position repeats the previous value (curve type A03).
        current = values.get(position, current)
        points.append(Point(start + (position - 1) * step, current, minutes))
    return points


def _acknowledgement_error(root: Element, query: str) -> EntsoeError:
    """Turn an ``Acknowledgement_MarketDocument`` into the error it stands for.

    It means no data only when the reason text says "No matching data found". Any other
    acknowledgement (for example a too large request) is an ``EntsoeError`` with its text.
    """
    reason = _child(root, "Reason")
    code = _text(reason, "code")
    text = _text(reason, "text")
    if NO_DATA_TEXT in text.lower():
        return NoDataError(query)
    return EntsoeError(f"{query}: ENTSO-E answered code {code}: {text}")


def parse_document(document: str | bytes, query: str) -> list[Point]:
    """Parse a raw ENTSO-E document into points, ordered by time.

    ``query`` names the request for error messages and must not contain the token.
    Raises ``NoDataError`` for an acknowledgement saying there is no matching data and
    ``EntsoeError`` for any other acknowledgement.
    """
    try:
        root = DefusedET.fromstring(document)
    except DefusedET.ParseError as exc:
        msg = f"{query}: the response is not valid XML"
        raise ParseError(msg) from exc
    except DefusedXmlException:
        # Not chained: the refusal message can repeat parts of the document.
        msg = (
            f"{query}: the document uses entities, a DTD or external references, which are refused"
        )
        raise ParseError(msg) from None
    kind = _local(root.tag)
    if kind == "Acknowledgement_MarketDocument":
        raise _acknowledgement_error(root, query)
    points: list[Point] = []
    for series in _children(root, "TimeSeries"):
        for period in _children(series, "Period"):
            points.extend(_parse_period(period, query))
    if not points:
        msg = f"{query}: the {kind} holds no points"
        raise ParseError(msg)
    return sorted(points, key=lambda p: p.ts_utc)


def month_chunks(start: date, end: date) -> list[tuple[date, date]]:
    """Split the delivery days ``[start, end)`` at calendar month boundaries."""
    chunks: list[tuple[date, date]] = []
    cursor = start
    while cursor < end:
        first_of_next = (cursor.replace(day=1) + timedelta(days=32)).replace(day=1)
        stop = min(first_of_next, end)
        chunks.append((cursor, stop))
        cursor = stop
    return chunks


def window_bounds(start: date, end: date) -> tuple[datetime, datetime]:
    """Return the UTC bounds ``[period_start, period_end)`` of the Brussels delivery days."""
    return day_bounds(start, MARKET_TZ)[0], day_bounds(end - timedelta(days=1), MARKET_TZ)[1]


def describe_query(series_id: str, start: date, end: date) -> str:
    """Name a request without the token."""
    return f"{series_id} for delivery days {start.isoformat()} to {end.isoformat()} (exclusive)"


def _error_from_body(body: bytes, query: str) -> EntsoeError | None:
    """Return the error an HTTP 400 body stands for, or None if it is not an acknowledgement."""
    try:
        root = DefusedET.fromstring(body)
        if _local(root.tag) != "Acknowledgement_MarketDocument":
            return None
        return _acknowledgement_error(root, query)
    except DefusedET.ParseError, ValueError, ParseError:
        return None


class EntsoeClient:
    """Fetches ENTSO-E documents. The token is only used as a query parameter."""

    def __init__(
        self,
        token: SecretStr,
        *,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._token = token
        self._fetcher = Fetcher(
            max_per_second=MAX_REQUESTS_PER_SECOND, transport=transport, sleep=sleep, clock=clock
        )

    def __repr__(self) -> str:
        return "EntsoeClient(token=**********)"

    def close(self) -> None:
        """Close the underlying HTTP client."""
        self._fetcher.close()

    def fetch_raw(self, series_id: str, start: date, end: date) -> bytes:
        """Fetch the raw document for the delivery days ``[start, end)`` (Brussels days)."""
        period_start, period_end = window_bounds(start, end)
        params = {
            **QUERIES[series_id],
            "periodStart": period_start.strftime(PERIOD_FORMAT),
            "periodEnd": period_end.strftime(PERIOD_FORMAT),
        }
        response = self._fetcher.get(
            BASE_URL, params, secret_params={"securityToken": self._token.get_secret_value()}
        )
        if response.status_code != httpx.codes.OK:
            query = describe_query(series_id, start, end)
            if response.status_code == httpx.codes.BAD_REQUEST:
                error = _error_from_body(response.content, query)
                if error is not None:
                    raise error
            msg = f"ENTSO-E answered HTTP {response.status_code} for {query}"
            raise EntsoeError(msg)
        return response.content
