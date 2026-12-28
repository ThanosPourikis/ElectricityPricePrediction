"""The daily run: which steps run, for which days, in Athens time (DEC-050).

Each step that fetches, forecasts or exports is an ``epp`` command in a process of its own with a
time limit, so a step that fails, hangs or runs out of memory never stops the ones after it. The
chain fails (exit status 1) if any step did. One run at a time: the others wait.
"""

import fcntl
import logging
import subprocess
import sys
from collections.abc import Generator
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from typing import Final

from epp.backtest.run import actual_prices
from epp.config import Settings
from epp.ingest import admie
from epp.jobs.score import missing_prices
from epp.store.db import connect
from epp.store.forecasts import read_forecasts
from epp.store.observations import Snapshot
from epp.timegrid import ISSUE_TZ, issue_time

logger = logging.getLogger(__name__)

JOBS: Final = ("ingest", "forecast", "score", "catch-up")
MODEL: Final = "average_full"
# Delivery days before tomorrow that are ingested and scored again, to close the gap of a machine
# that was off. Ingest skips what is stored and a score is replaced by the same one.
LOOKBACK: Final = timedelta(days=7)
LOCK_FILE: Final = "daily.lock"
# Seconds. On the CPU average_full takes about 20 minutes on 4 threads, longer on a slow machine,
# and the first one also downloads the weights. Started at 10:00, it ends before the gate closure.
TIMEOUTS: Final = {"ingest": 1200, "forecast": 7200, "score": 600, "export": 600}


def tomorrow(now: datetime) -> date:
    """Return the delivery day after the Athens date of ``now``."""
    return now.astimezone(ISSUE_TZ).date() + timedelta(days=1)


def run_step(*args: str) -> bool:
    """Run ``epp`` with ``args`` in a new process. Returns whether it succeeded."""
    command = [sys.executable, "-m", "epp", *args]
    logger.info("daily step: epp %s", " ".join(args))
    try:
        done = subprocess.run(command, check=False, timeout=TIMEOUTS[args[0]])  # noqa: S603
    except subprocess.TimeoutExpired:
        logger.exception("epp %s ran out of time and was killed", args[0])
        return False
    if done.returncode:
        logger.error("epp %s failed with exit status %d", args[0], done.returncode)
    return done.returncode == 0


def _ingest(day: date) -> bool:
    start, end = day - LOOKBACK, day + timedelta(days=1)
    return run_step("ingest", "--source", "all", "--start", str(start), "--end", str(end))


def _export(settings: Settings) -> bool:
    return run_step("export", "--output", str(settings.export_dir))


def _forecast(settings: Settings, day: date) -> list[str]:
    """Ingest, forecast ``day`` and export. Returns the steps that failed."""
    done = {
        "ingest": _ingest(day),
        "forecast": run_step("forecast", "--day", str(day), "--model", MODEL),
        "export": _export(settings),
    }
    return [step for step, ok in done.items() if not ok]


def _score(settings: Settings, now: datetime) -> list[str]:
    """Ingest, score the live forecasts whose prices are out, and export."""
    last = tomorrow(now)
    failed = [] if _ingest(last) else ["ingest"]
    today = last - timedelta(days=1)
    due: list[date] = []
    with connect(settings) as conn:
        snapshot = Snapshot(conn, datetime.now(UTC))
        for back in range(LOOKBACK.days, -1, -1):
            day = last - timedelta(days=back)
            made = read_forecasts(conn, day)["created_at"]
            if not (made < admie.gate_closure(day)).any():
                continue
            if not missing_prices(actual_prices(snapshot, day, day + timedelta(days=1)), day):
                due.append(day)
            elif day > today:
                logger.info("the prices of %s are not published yet", day)
            else:
                logger.error("the prices of %s are still missing", day)
                failed.append(f"score {day}")
    failed += [f"score {day}" for day in due if not run_step("score", "--day", str(day))]
    if not _export(settings):
        failed.append("export")
    return failed


def _catch_up(settings: Settings, now: datetime) -> list[str]:
    """Forecast tomorrow if its issue time has passed and no forecast of it is stored.

    A forecast made after the gate closure reads the same data and is stored as not live
    (DEC-040): it is never scored and never replaces a live one.
    """
    day = tomorrow(now)
    if now < issue_time(day):
        logger.info("nothing to catch up: the forecast of %s is not due yet", day)
        return []
    with connect(settings) as conn:
        stored = read_forecasts(conn, day)
    if (stored["model"] == MODEL).any():
        logger.info("nothing to catch up: %s has its forecast", day)
        return []
    logger.warning("catching up: no forecast of %s is stored", day)
    return _forecast(settings, day)


@contextmanager
def _one_at_a_time(settings: Settings) -> Generator[None]:
    """Hold a file lock in the data directory, which the containers of the jobs share."""
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    with (settings.data_dir / LOCK_FILE).open("w") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def run_daily(settings: Settings, job: str, *, now: datetime | None = None) -> list[str]:
    """Run the daily job ``job`` (one of ``JOBS``). Returns the steps that failed."""
    with _one_at_a_time(settings):
        now = now or datetime.now(UTC)
        if job == "ingest":
            return [] if _ingest(tomorrow(now)) else ["ingest"]
        if job == "forecast":
            return _forecast(settings, tomorrow(now))
        if job == "score":
            return _score(settings, now)
        return _catch_up(settings, now)
