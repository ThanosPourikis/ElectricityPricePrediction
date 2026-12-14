"""Command line interface for ``epp``."""

import argparse
import logging
import platform
from collections.abc import Sequence

from epp import __version__
from epp.config import get_settings
from epp.logging import configure_logging

logger = logging.getLogger(__name__)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="epp", description="Greek day-ahead electricity price forecasting."
    )
    subparsers = parser.add_subparsers(dest="command")
    subparsers.add_parser("info", help="log the version and the active settings")
    return parser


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

    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
