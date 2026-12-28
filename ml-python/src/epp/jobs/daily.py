"""The daily run: which steps run, for which days, in Athens time (DEC-050).

Each step that fetches, forecasts or exports is an ``epp`` command in a process of its own with a
time limit, so a step that fails, hangs or runs out of memory never stops the ones after it. A
forecast step that stored nothing is followed by one that stores the EPF naive forecast. With
places other than ``local`` in ``EPP_FORECAST_ON``, the forecast is tried on each in order and, if
they all fail, made on this machine. The chain fails (exit status 1) if any step did. One run at a
time: the others wait.
"""

import fcntl
import logging
import os
import signal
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
from epp.store.forecasts import StoredRun, read_forecasts, read_runs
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
# and the first one also downloads the weights. From 10:00, ingest, a forecast on each of the two
# other machines ("remote"), one on this machine and the EPF naive forecast that replaces a killed
# one end before the gate closure at 13:00 (a test checks it). The export runs after the forecast is
# stored: its first run builds the file of every month, which takes about 7 minutes on a fast
# machine.
TIMEOUTS: Final = {
    "ingest": 1200,
    "remote": 900,
    "forecast": 6300,
    "naive": 600,
    "score": 600,
    "export": 1800,
}


def tomorrow(now: datetime) -> date:
    """Return the delivery day after the Athens date of ``now``."""
    return now.astimezone(ISSUE_TZ).date() + timedelta(days=1)


def run_step(*args: str, limit: str | None = None) -> bool:
    """Run ``epp`` with ``args`` in a new process. Returns whether it succeeded.

    ``limit`` is the key of the time limit in ``TIMEOUTS``, by default the command. The process
    leads a group of its own, and all of the group is killed with it: no child of a killed step
    keeps running, with the memory and the database connection it holds.
    """
    command = [sys.executable, "-m", "epp", *args]
    logger.info("daily step: epp %s", " ".join(args))
    with subprocess.Popen(command, start_new_session=True) as step:  # noqa: S603 (our own code)
        try:
            code = step.wait(timeout=TIMEOUTS[limit or args[0]])
        except subprocess.TimeoutExpired:
            logger.exception("epp %s ran out of time and was killed", args[0])
            return False
        finally:
            # Also on an interrupt: the group does not get the signals of the terminal.
            if step.poll() is None:
                os.killpg(step.pid, signal.SIGKILL)
    if code:
        logger.error("epp %s failed with exit status %d", args[0], code)
    return code == 0


def _stored_run(settings: Settings, day: date) -> StoredRun | None:
    """Return the stored run of the scheduled model for ``day``, if there is one."""
    with connect(settings) as conn:
        return next((run for run in read_runs(conn, MODEL) if run.delivery_day == day), None)


def _ingest(day: date) -> bool:
    start, end = day - LOOKBACK, day + timedelta(days=1)
    return run_step("ingest", "--source", "all", "--start", str(start), "--end", str(end))


def _export(settings: Settings) -> bool:
    return run_step("export", "--output", str(settings.export_dir))


def _forecast(settings: Settings, day: date) -> list[str]:
    """Ingest, forecast ``day`` and export. Returns the steps that failed."""
    forecast = ("forecast", "--day", str(day), "--model", MODEL)
    done = {"ingest": _ingest(day)}
    made = False
    for on in settings.forecast_on:
        if made or on == "local":
            break
        made = run_step(*forecast, "--on", on, limit="remote")
        if not made:
            logger.warning("the forecast on %s failed, trying the next place", on)
    done["forecast"] = made or run_step(*forecast, "--on", "local")
    # A step that was killed, or ran out of memory, could not store its own fallback.
    if not done["forecast"] and _stored_run(settings, day) is None:
        done["naive forecast"] = run_step(*forecast, "--naive", limit="naive")
    done["export"] = _export(settings)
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
    """Forecast tomorrow if its issue time has passed and no forecast of the model is stored.

    Before the gate closure a stored fallback is tried again: the outage that caused it may be
    over. A forecast made after the gate closure reads the same data and is stored as not live
    (DEC-040): it is never scored and never replaces a live one.
    """
    day = tomorrow(now)
    if now < issue_time(day):
        logger.info("nothing to catch up: the forecast of %s is not due yet", day)
        return []
    stored = _stored_run(settings, day)
    if stored is not None and not (stored.fallback and now < admie.gate_closure(day)):
        logger.info("nothing to catch up: %s has its forecast", day)
        return []
    reason = "no forecast is stored" if stored is None else "the stored forecast is a fallback"
    logger.warning("catching up %s: %s", day, reason)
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
