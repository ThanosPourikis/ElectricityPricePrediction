"""Record raw source files as test fixtures, using the same code as the ingest.

Run from the repository root:

    uv --directory ml-python run python scripts/record_fixtures.py openmeteo \
        --run 2025-10-25T00:00 --run 2025-10-25T12:00
    uv --directory ml-python run python scripts/record_fixtures.py henex --day 2025-10-26
    uv --directory ml-python run python scripts/record_fixtures.py admie --day 2025-10-26

The files are saved byte for byte under tests/fixtures/<source>/ (the ADMIE listing as JSON).
"""

import argparse
import json
import logging
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from epp.config import get_settings
from epp.ingest import admie, henex
from epp.ingest.openmeteo import MODEL, OpenMeteoClient
from epp.ingest.web import make_session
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


def _target(source: str) -> Path:
    target = FIXTURES / source
    target.mkdir(parents=True, exist_ok=True)
    return target


def _record_openmeteo(runs: Sequence[datetime]) -> None:
    target = _target("openmeteo")
    with make_session() as session:
        client = OpenMeteoClient(session)
        for run in runs:
            path = target / f"{MODEL}_run_{run.strftime('%Y-%m-%dT%H%MZ')}.json"
            path.write_bytes(client.fetch_raw(run))
            logger.info("recorded %s", path.name)


def _record_henex(days: Sequence[date]) -> None:
    target = _target("henex")
    data_dir = get_settings().data_dir
    with make_session() as session:
        for day in days:
            for name, raw in henex.fetch_results(session, day, day + timedelta(days=1), data_dir):
                (target / name).write_bytes(raw)
                logger.info("recorded %s", name)


def _record_admie(days: Sequence[date]) -> None:
    target = _target("admie")
    with make_session() as session:
        for day in days:
            for category in admie.CATEGORIES:
                listing = admie.fetch_listing(session, category, day, day)
                path = target / f"listing_{category}_{day:%Y%m%d}.json"
                path.write_text(json.dumps(listing, indent=1) + "\n", encoding="utf-8")
                logger.info("recorded %s", path.name)
                listed = admie.list_files(session, category, day, day + timedelta(days=1))
                for item, raw in admie.fetch_files(session, listed):
                    path = target / item.url.rsplit("/", 1)[-1]
                    path.write_bytes(raw)
                    logger.info("recorded %s", path.name)


def main(argv: Sequence[str] | None = None) -> int:
    """Record the requested fixtures and return the exit code."""
    configure_logging(get_settings())
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="source", required=True)
    weather = sub.add_parser("openmeteo")
    weather.add_argument("--run", type=_run_time, action="append", required=True)
    for name in ("henex", "admie"):
        sub.add_parser(name).add_argument(
            "--day", type=date.fromisoformat, action="append", required=True
        )
    args = parser.parse_args(argv)
    if args.source == "openmeteo":
        _record_openmeteo(args.run)
    elif args.source == "henex":
        _record_henex(args.day)
    else:
        _record_admie(args.day)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
