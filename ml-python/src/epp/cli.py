"""Command line interface for ``epp``."""

import argparse
import logging
import platform
from collections.abc import Callable, Sequence
from datetime import date, datetime
from pathlib import Path
from typing import get_args

from epp import __version__
from epp.backtest.leaderboard import write_leaderboard
from epp.backtest.run import run_backtest
from epp.config import ForecastOn, Settings, get_settings
from epp.errors import EppError
from epp.ingest.openmeteo import OpenMeteoClient
from epp.ingest.pipeline import ingest_admie, ingest_henex, ingest_openmeteo
from epp.ingest.ratelimit import HostLimits, RateBudgetExhaustedError
from epp.ingest.web import make_session
from epp.jobs.daily import JOBS as DAILY_JOBS
from epp.jobs.daily import run_daily
from epp.jobs.export import run_export
from epp.jobs.forecast import MODELS as FORECAST_MODELS
from epp.jobs.forecast import run_forecast
from epp.jobs.score import run_score
from epp.logging import configure_logging
from epp.models import SPECS
from epp.store.db import connect

logger = logging.getLogger(__name__)

SOURCES = ("henex", "admie", "openmeteo", "all")
# The request counts of the rate limits, in ``EPP_DATA_DIR``.
RATE_LIMITS_FILE = "rate_limits.sqlite"


def _iso_date(text: str) -> date:
    try:
        return date.fromisoformat(text)
    except ValueError:
        msg = f"{text!r} is not a date in YYYY-MM-DD form"
        raise argparse.ArgumentTypeError(msg) from None


def _aware_datetime(text: str) -> datetime:
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        msg = f"{text!r} is not a date and time like 2026-12-15T17:00:00+02:00"
        raise argparse.ArgumentTypeError(msg) from None
    if moment.tzinfo is None:
        msg = f"{text!r} has no time zone: add an offset such as +02:00 or Z"
        raise argparse.ArgumentTypeError(msg)
    return moment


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
    backtest = subparsers.add_parser(
        "backtest",
        help="score the baseline forecasts and the chosen models",
    )
    backtest.add_argument("--start", type=_iso_date, required=True, help="first delivery day")
    backtest.add_argument(
        "--end", type=_iso_date, required=True, help="end delivery day, exclusive"
    )
    backtest.add_argument(
        "--models",
        nargs="+",
        choices=tuple(SPECS),
        default=[],
        help="Ridge, LEAR, tree, DDNN, Chronos-2, TabPFN-2 and average models to score as well "
        "(baselines always run)",
    )
    backtest.add_argument(
        "--data-cutoff",
        type=_aware_datetime,
        help="read only data retrieved by this time, with a time zone, e.g. "
        "2026-12-15T17:00:00+02:00 (default: now). The same cut-off reruns a run on the same data",
    )
    report = subparsers.add_parser("report", help="rank the models of recorded backtest runs")
    report.add_argument("runs", type=Path, nargs="+", help="folders of backtest runs")
    forecast = subparsers.add_parser("forecast", help="forecast a delivery day and store it")
    forecast.add_argument("--day", type=_iso_date, required=True, help="delivery day")
    forecast.add_argument("--model", choices=FORECAST_MODELS, required=True)
    forecast.add_argument(
        "--naive",
        action="store_true",
        help="do not run the model: store the EPF naive forecast as its fallback",
    )
    forecast.add_argument(
        "--on",
        choices=get_args(ForecastOn),
        default="local",
        help="where the pretrained models run (default: local, whatever EPP_FORECAST_ON says)",
    )
    score = subparsers.add_parser("score", help="score the stored forecasts of a delivery day")
    score.add_argument("--day", type=_iso_date, required=True, help="delivery day")
    export = subparsers.add_parser("export", help="write the JSON files of the website")
    export.add_argument("--output", type=Path, required=True, help="directory of the files")
    export.add_argument(
        "--with-actuals",
        action="store_true",
        help="include actual prices (only where the HEnEx terms allow publishing them)",
    )
    export.add_argument(
        "--leaderboard-run",
        type=Path,
        action="append",
        default=[],
        help="folder of an epp backtest run for leaderboard.json and the model files (repeatable)",
    )
    export.add_argument(
        "--history-run",
        type=Path,
        action="append",
        default=[],
        help="folder of a longer backtest run for the model files of the years the leaderboard "
        "runs do not cover (repeatable)",
    )
    export.add_argument(
        "--all-months",
        action="store_true",
        help="write every market-YYYY-MM.json again, for data that was backfilled",
    )

    daily = subparsers.add_parser("daily", help="run a job of the daily schedule for today")
    daily.add_argument("job", choices=DAILY_JOBS)
    return parser


def _run_ingest(settings: Settings, source: str, start: date, end: date) -> list[str]:
    """Run the wanted sources one after the other. Returns the sources that failed."""
    failed: list[str] = []
    limits = settings.data_dir / RATE_LIMITS_FILE
    with connect(settings) as conn, make_session(HostLimits(limits)) as session:
        jobs: dict[str, Callable[[], object]] = {
            "henex": lambda: ingest_henex(conn, session, start, end, settings.data_dir),
            "admie": lambda: ingest_admie(conn, session, start, end),
            "openmeteo": lambda: ingest_openmeteo(conn, OpenMeteoClient(session), start, end),
        }
        for name, job in jobs.items():
            if source in (name, "all"):
                try:
                    job()
                except RateBudgetExhaustedError as exc:
                    # An expected stop, not a crash: one line, and a rerun continues.
                    logger.error("ingest of %s stopped: %s", name, exc)  # noqa: TRY400
                    failed.append(name)
                except EppError:
                    logger.exception("ingest of %s failed", name)
                    failed.append(name)
    return failed


def _run_backtest(
    settings: Settings, start: date, end: date, models: Sequence[str], cutoff: datetime | None
) -> int:
    """Score the baselines and the models, log where the report is. Returns the exit code."""
    try:
        with connect(settings) as conn:
            report = run_backtest(
                conn, start, end, settings.data_dir / "backtests", models, cutoff=cutoff
            )
    except EppError:
        logger.exception("backtest failed")
        return 1
    logger.info("backtest report written to %s", report)
    return 0


def _run_report(settings: Settings, runs: Sequence[Path]) -> int:
    """Write the leaderboard of the runs, log where it is. Returns the exit code."""
    try:
        with connect(settings) as conn:
            path = write_leaderboard(conn, runs, settings.data_dir / "leaderboards")
    except EppError:
        logger.exception("report failed")
        return 1
    logger.info("leaderboard written to %s", path)
    return 0


def _run_job(settings: Settings, args: argparse.Namespace) -> int:
    """Run the daily job ``forecast``, ``score`` or ``export``. Returns the exit code."""
    try:
        with connect(settings) as conn:
            if args.command == "forecast":
                run_forecast(conn, args.day, args.model, naive=args.naive, on=args.on)
            elif args.command == "score":
                run_score(conn, args.day)
            else:
                run_export(
                    conn,
                    args.output,
                    with_actuals=args.with_actuals or settings.export_with_actuals,
                    leaderboard_runs=args.leaderboard_run,
                    history_runs=args.history_run,
                    all_months=args.all_months,
                )
    except EppError:
        logger.exception("%s failed", args.command)
        return 1
    return 0


def _run_daily(settings: Settings, job: str) -> int:
    """Run a job of the daily schedule. Returns the exit code."""
    try:
        failed = run_daily(settings, job)
    except EppError:
        logger.exception("daily %s failed", job)
        return 1
    if failed:
        logger.error("daily %s: failed steps: %s", job, ", ".join(failed))
        return 1
    return 0


def main(argv: Sequence[str] | None = None) -> int:  # noqa: PLR0911 (one return per command)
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
            failed = _run_ingest(settings, args.source, args.start, args.end)
        except EppError:
            logger.exception("ingest failed")
            return 1
        if failed:
            logger.error("ingest failed for: %s", ", ".join(failed))
            return 1
        return 0

    if args.command == "backtest":
        if args.end <= args.start:
            parser.error("--end must be after --start")
        return _run_backtest(settings, args.start, args.end, args.models, args.data_cutoff)

    if args.command == "report":
        return _run_report(settings, args.runs)

    if args.command in ("forecast", "score", "export"):
        return _run_job(settings, args)

    if args.command == "daily":
        return _run_daily(settings, args.job)

    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
