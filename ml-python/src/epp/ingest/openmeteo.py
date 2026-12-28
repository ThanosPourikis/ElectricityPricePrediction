"""Open-Meteo Single Runs API: ECMWF IFS forecasts as issued, per model run.

Weather data by Open-Meteo.com (https://open-meteo.com/), CC BY 4.0.
"""

import json
import logging
import math
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Final

import requests

from epp.errors import EppError
from epp.ingest.web import FetchError, LimitedSession, get, make_session
from epp.timegrid import Point

logger = logging.getLogger(__name__)

BASE_URL: Final = "https://single-runs-api.open-meteo.com/v1/forecast"
MODEL: Final = "ecmwf_ifs"
FORECAST_HOURS: Final = 72
RUN_HOURS: Final = (0, 12)
# The earliest run the Single Runs API serves.
FIRST_RUN: Final = datetime(2024, 3, 14, 0, 0, tzinfo=UTC)
_NOT_AVAILABLE_MARKER: Final = "model run is not available"


@dataclass(frozen=True)
class City:
    """A weather location."""

    name: str
    latitude: float
    longitude: float


CITIES: Final = (
    City("athens", 37.98, 23.73),
    City("thessaloniki", 40.64, 22.94),
    City("patra", 38.25, 21.73),
    City("pireas", 37.94, 23.65),
    City("hraklio", 35.34, 25.13),
    City("larissa", 39.64, 22.42),
)

# Variable name to unit, as stored in the series table.
VARIABLES: Final = {
    "temperature_2m": "degC",
    "wind_speed_10m": "m/s",
    "cloud_cover": "%",
    "shortwave_radiation": "W/m2",
}
# Open-Meteo labels these with the end of the hour they average. Points are stored with the
# start of their interval, so they move back one hour. The other variables are instantaneous
# values at the label time.
PRECEDING_HOUR_MEANS: Final = frozenset({"shortwave_radiation"})

# The calls one request counts as against the limits of ``ratelimit.HOST_RATES``. The pricing
# page (https://open-meteo.com/en/pricing) counts a request as one call, and as more only for over
# 10 variables or over 14 days, which this request stays under (4 variables, 72 hours). It does not
# document locations. A backfill on 2026-12-14 hit the hourly limit (HTTP 429), so a request counts
# as one call per location, the safe reading.
CALLS_PER_REQUEST: Final = len(CITIES)


def series_id(city: str, variable: str) -> str:
    """Return the series id for a city and variable."""
    return f"openmeteo.{MODEL}.{city}.{variable}"


SERIES_IDS: Final = tuple(series_id(c.name, v) for c in CITIES for v in VARIABLES)


class OpenMeteoError(EppError):
    """An Open-Meteo response could not be used."""


class RunNotAvailableError(OpenMeteoError):
    """The requested model run is not (or no longer) served."""

    def __init__(self, run: datetime) -> None:
        super().__init__(f"model run {run.isoformat()} is not available")
        self.run = run


def run_times(start: date, end: date) -> list[datetime]:
    """Return the 00 and 12 UTC runs for run dates ``start - 2 days`` to ``end - 1 day``.

    Runs before ``FIRST_RUN`` are dropped and the clamp is logged.
    """
    runs: list[datetime] = []
    day = start - timedelta(days=2)
    while day < end:
        runs.extend(datetime(day.year, day.month, day.day, h, tzinfo=UTC) for h in RUN_HOURS)
        day += timedelta(days=1)
    kept = [r for r in runs if r >= FIRST_RUN]
    if len(kept) < len(runs):
        logger.info(
            "runs before %s are not served, skipped %d",
            FIRST_RUN.isoformat(),
            len(runs) - len(kept),
        )
    return kept


def parse_run(document: str | bytes, run: datetime) -> dict[str, list[Point]]:
    """Parse a Single Runs response for all cities into points per series id.

    Null values are skipped. Preceding-hour means are stored at the start of their hour.
    The response is a JSON list in the order of ``CITIES``.
    """
    try:
        body = json.loads(document)
    except json.JSONDecodeError:
        msg = f"run {run.isoformat()}: the response is not valid JSON"
        raise OpenMeteoError(msg) from None
    if not isinstance(body, list) or len(body) != len(CITIES):
        msg = f"run {run.isoformat()}: expected a list of {len(CITIES)} locations"
        raise OpenMeteoError(msg)
    result: dict[str, list[Point]] = {}
    for city, location in zip(CITIES, body, strict=True):
        try:
            result.update(_parse_location(city, location, run))
        except KeyError, TypeError, ValueError:
            msg = f"run {run.isoformat()}: {city.name} has a missing or malformed field"
            raise OpenMeteoError(msg) from None
    return result


def _number(value: object) -> float:
    if not isinstance(value, int | float | str):
        raise TypeError
    return float(value)


def _parse_location(city: City, location: object, run: datetime) -> dict[str, list[Point]]:
    # A wrong type raises TypeError, which the caller reports as a malformed field.
    if not isinstance(location, dict) or not isinstance(hourly := location["hourly"], dict):
        raise TypeError
    times = [datetime.fromisoformat(t).replace(tzinfo=UTC) for t in hourly["time"]]
    result: dict[str, list[Point]] = {}
    for variable in VARIABLES:
        values = hourly[variable]
        if not isinstance(values, list):
            raise TypeError
        shift = timedelta(hours=1) if variable in PRECEDING_HOUR_MEANS else timedelta()
        if len(values) != len(times):
            msg = f"run {run.isoformat()}: {city.name} {variable} has the wrong length"
            raise OpenMeteoError(msg)
        points = [
            Point(ts - shift, _number(v), 60)
            for ts, v in zip(times, values, strict=True)
            if v is not None
        ]
        if not all(math.isfinite(point.value) for point in points):
            msg = f"run {run.isoformat()}: {city.name} {variable} has a value that is not finite"
            raise OpenMeteoError(msg)
        result[series_id(city.name, variable)] = points
    return result


def _reason(response: requests.Response) -> str | None:
    """Return the ``reason`` text of an Open-Meteo error body, if it has one."""
    try:
        body = response.json()
    except ValueError:
        return None
    reason = body.get("reason") if isinstance(body, dict) else None
    return reason if isinstance(reason, str) else None


class OpenMeteoClient:
    """Fetches model runs for all cities in one request."""

    def __init__(self, session: LimitedSession | None = None) -> None:
        self._session = session or make_session()

    def fetch_raw(self, run: datetime) -> bytes:
        """Fetch the raw JSON for one run. Raises ``RunNotAvailableError`` if it is not served."""
        params: dict[str, str | int] = {
            "latitude": ",".join(str(c.latitude) for c in CITIES),
            "longitude": ",".join(str(c.longitude) for c in CITIES),
            "models": MODEL,
            "run": run.strftime("%Y-%m-%dT%H:%M"),
            "hourly": ",".join(VARIABLES),
            "wind_speed_unit": "ms",
            "timezone": "GMT",
            "forecast_hours": FORECAST_HOURS,
        }
        try:
            response = get(self._session, BASE_URL, params, weight=CALLS_PER_REQUEST)
            return bytes(response.content)
        except FetchError as err:
            response = err.response
            if response is None or response.status_code != requests.codes.bad_request:
                raise
            if _NOT_AVAILABLE_MARKER in response.text:
                raise RunNotAvailableError(run) from err
            msg = f"Open-Meteo answered HTTP 400 for run {run.isoformat()}"
            reason = _reason(response)
            raise OpenMeteoError(f"{msg}: {reason}" if reason else msg) from err
