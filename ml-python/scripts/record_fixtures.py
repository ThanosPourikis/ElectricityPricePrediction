"""Record raw API responses as test fixtures, using the same clients as the ingest.

Run from the repository root:

    uv --directory ml-python run python scripts/record_fixtures.py openmeteo \
        --run 2025-10-25T00:00 --run 2025-10-25T12:00
    uv --directory ml-python run python scripts/record_fixtures.py entsoe \
        --start 2025-10-25 --end 2025-10-28

The responses are saved byte for byte under tests/fixtures/<source>/.
"""

import argparse
import logging
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from epp.config import get_settings
from epp.errors import MissingSettingError
from epp.ingest.entsoe import QUERIES, EntsoeClient
from epp.ingest.openmeteo import MODEL, OpenMeteoClient
from epp.logging import configure_logging

logger = logging.getLogger(__name__)

FIXTURES = Path(__file__).resolve().parent.parent / "tests" / "fixtures"


def _run_time(text: str) -> datetime:
    """Parse a run time. A value without an offset means UTC; any other offset is refused."""
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        msg = f"{text!r} is not an ISO date and time"
        raise argparse.ArgumentTypeError(msg) from None
    if moment.tzinfo is None:
        return moment.replace(tzinfo=UTC)
    if moment.utcoffset() != timedelta(0):
        msg = f"{text!r} has an offset other than UTC; give the run time in UTC"
        raise argparse.ArgumentTypeError(msg)
    return moment.astimezone(UTC)


def _record_openmeteo(runs: Sequence[datetime]) -> None:
    target = FIXTURES / "openmeteo"
    target.mkdir(parents=True, exist_ok=True)
    client = OpenMeteoClient()
    try:
        for run in runs:
            path = target / f"{MODEL}_run_{run.strftime('%Y-%m-%dT%H%MZ')}.json"
            path.write_bytes(client.fetch_raw(run))
            logger.info("recorded %s", path.name)
    finally:
        client.close()


def _record_entsoe(start: date, end: date) -> None:
    token = get_settings().entsoe_api_token
    if token is None:
        raise MissingSettingError("EPP_ENTSOE_API_TOKEN")
    target = FIXTURES / "entsoe"
    target.mkdir(parents=True, exist_ok=True)
    client = EntsoeClient(token)
    try:
        for series_id in QUERIES:
            path = target / f"{series_id}_{start.isoformat()}_{end.isoformat()}.xml"
            path.write_bytes(client.fetch_raw(series_id, start, end))
            logger.info("recorded %s", path.name)
    finally:
        client.close()


def main(argv: Sequence[str] | None = None) -> int:
    """Record the requested fixtures and return the exit code."""
    configure_logging(get_settings())
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="source", required=True)
    weather = sub.add_parser("openmeteo")
    weather.add_argument("--run", type=_run_time, action="append", required=True)
    market = sub.add_parser("entsoe")
    market.add_argument("--start", type=date.fromisoformat, required=True)
    market.add_argument("--end", type=date.fromisoformat, required=True)
    args = parser.parse_args(argv)
    if args.source == "openmeteo":
        _record_openmeteo(args.run)
    else:
        _record_entsoe(args.start, args.end)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
