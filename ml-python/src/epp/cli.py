"""Command line interface for ``epp``."""

import argparse
import logging
import platform
from collections.abc import Sequence
from datetime import UTC, date, datetime

from epp import __version__
from epp.config import Settings, get_settings
from epp.errors import EppError, MissingSettingError
from epp.ingest.entsoe import EntsoeClient
from epp.ingest.openmeteo import OpenMeteoClient
from epp.ingest.pipeline import ingest_entsoe, ingest_openmeteo
from epp.logging import configure_logging
from epp.store.db import connect

logger = logging.getLogger(__name__)

SOURCES = ("entsoe", "openmeteo", "all")


def _iso_date(text: str) -> date:
    try:
        return date.fromisoformat(text)
    except ValueError:
        msg = f"{text!r} is not a date in YYYY-MM-DD form"
        raise argparse.ArgumentTypeError(msg) from None


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="epp", description="Greek day-ahead electricity price forecasting."
    )
    subparsers = parser.add_subparsers(dest="command")
    subparsers.add_parser("info", help="log the version and the active settings")
    ingest = subparsers.add_parser("ingest", help="fetch data and store it in Postgres")
    ingest.add_argument("--source", choices=SOURCES, required=True)
    ingest.add_argument("--start", type=_iso_date, required=True, help="first delivery day")
    ingest.add_argument("--end", type=_iso_date, required=True, help="end delivery day, exclusive")
    return parser


def _run_ingest(settings: Settings, source: str, start: date, end: date) -> None:
    token = settings.entsoe_api_token
    if source in ("entsoe", "all") and token is None:
        raise MissingSettingError("EPP_ENTSOE_API_TOKEN")
    now = datetime.now(UTC)
    with connect(settings) as conn:
        if source in ("openmeteo", "all"):
            weather = OpenMeteoClient()
            try:
                ingest_openmeteo(conn, weather, start, end, now)
            finally:
                weather.close()
        if source in ("entsoe", "all") and token is not None:
            entsoe = EntsoeClient(token)
            try:
                ingest_entsoe(conn, entsoe, start, end, now)
            finally:
                entsoe.close()


def main(argv: Sequence[str] | None = None) -> int:
    """Run the CLI and return the process exit code."""
    settings = get_settings()
    configure_logging(settings)
    logger.info("epp started", extra={"version": __version__})

    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.command == "info":
        logger.info("epp version %s", __version__)
        logger.info("python version %s", platform.python_version())
        logger.info("settings %s", settings.model_dump(mode="json"))
        return 0

    if args.command == "ingest":
        if args.end <= args.start:
            parser.error("--end must be after --start")
        try:
            _run_ingest(settings, args.source, args.start, args.end)
        except EppError:
            logger.exception("ingest failed")
            return 1
        return 0

    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
