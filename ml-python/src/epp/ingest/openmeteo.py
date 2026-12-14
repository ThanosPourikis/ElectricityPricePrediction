"""Open-Meteo Single Runs API: ECMWF IFS forecasts as issued, per model run.

Weather data by Open-Meteo.com (https://open-meteo.com/), CC BY 4.0.
"""

import json
import logging
import math
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any, Final

import httpx

from epp.errors import EppError
from epp.ingest.http import Fetcher
from epp.timegrid import Point

logger = logging.getLogger(__name__)

BASE_URL: Final = "https://single-runs-api.open-meteo.com/v1/forecast"
MODEL: Final = "ecmwf_ifs"
FORECAST_HOURS: Final = 72
MAX_REQUESTS_PER_SECOND: Final = 5.0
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


def _parse_location(city: City, location: Any, run: datetime) -> dict[str, list[Point]]:
    hourly = location["hourly"]
    times = [datetime.fromisoformat(t).replace(tzinfo=UTC) for t in hourly["time"]]
    result: dict[str, list[Point]] = {}
    for variable in VARIABLES:
        values = hourly[variable]
        shift = timedelta(hours=1) if variable in PRECEDING_HOUR_MEANS else timedelta()
        if len(values) != len(times):
            msg = f"run {run.isoformat()}: {city.name} {variable} has the wrong length"
            raise OpenMeteoError(msg)
        points = [
            Point(ts - shift, float(v), 60)
            for ts, v in zip(times, values, strict=True)
            if v is not None
        ]
        if not all(math.isfinite(point.value) for point in points):
            msg = f"run {run.isoformat()}: {city.name} {variable} has a value that is not finite"
            raise OpenMeteoError(msg)
        result[series_id(city.name, variable)] = points
    return result


def _reason(response: httpx.Response) -> str | None:
    """Return the ``reason`` text of an Open-Meteo error body, if it has one."""
    try:
        body = response.json()
    except ValueError:
        return None
    reason = body.get("reason") if isinstance(body, dict) else None
    return reason if isinstance(reason, str) else None


class OpenMeteoClient:
    """Fetches model runs for all cities in one request."""

    def __init__(
        self,
        *,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._fetcher = Fetcher(
            max_per_second=MAX_REQUESTS_PER_SECOND, transport=transport, sleep=sleep, clock=clock
        )

    def close(self) -> None:
        """Close the underlying HTTP client."""
        self._fetcher.close()

    def fetch_raw(self, run: datetime) -> bytes:
        """Fetch the raw JSON for one run. Raises ``RunNotAvailableError`` if it is not served."""
        params = {
            "latitude": ",".join(str(c.latitude) for c in CITIES),
            "longitude": ",".join(str(c.longitude) for c in CITIES),
            "models": MODEL,
            "run": run.strftime("%Y-%m-%dT%H:%M"),
            "hourly": ",".join(VARIABLES),
            "wind_speed_unit": "ms",
            "timezone": "GMT",
            "forecast_hours": str(FORECAST_HOURS),
        }
        response = self._fetcher.get(BASE_URL, params)
        if response.status_code == httpx.codes.OK:
            return response.content
        if (
            response.status_code == httpx.codes.BAD_REQUEST
            and _NOT_AVAILABLE_MARKER in response.text
        ):
            raise RunNotAvailableError(run)
        msg = f"Open-Meteo answered HTTP {response.status_code} for run {run.isoformat()}"
        if response.status_code == httpx.codes.BAD_REQUEST:
            reason = _reason(response)
            if reason:
                msg = f"{msg}: {reason}"
        raise OpenMeteoError(msg)
