"""The daily run: which steps run, for which days, and what a failed one leaves running."""

import logging
import os
import sys
import time
from contextlib import nullcontext
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path

import pandas as pd
import pytest
from helpers import REPO_ROOT

from epp.config import ForecastOn, Settings
from epp.ingest import admie
from epp.jobs import daily
from epp.models import remote
from epp.slots import intervals
from epp.store.forecasts import StoredRun
from epp.timegrid import issue_time

# 2026-12-28 12:00 Athens: tomorrow is the 29th, its issue time has passed, its gate has not.
NOON = datetime(2026, 12, 28, 10, 0, tzinfo=UTC)
TOMORROW = date(2026, 12, 29)


@pytest.mark.parametrize(
    ("now", "day"),
    [
        (datetime(2026, 12, 28, 21, 59, tzinfo=UTC), date(2026, 12, 29)),
        (datetime(2026, 12, 28, 22, 0, tzinfo=UTC), date(2026, 12, 30)),
        # Summer time: Athens is three hours ahead of UTC.
        (datetime(2026, 6, 10, 20, 59, tzinfo=UTC), date(2026, 6, 11)),
        (datetime(2026, 6, 10, 21, 0, tzinfo=UTC), date(2026, 6, 12)),
        # The night of the autumn clock change.
        (datetime(2026, 10, 24, 21, 0, tzinfo=UTC), date(2026, 10, 26)),
    ],
)
def test_tomorrow_follows_the_athens_calendar(now: datetime, day: date) -> None:
    assert daily.tomorrow(now) == day


class Steps:
    """Stands in for ``run_step``: records the steps and fails the ones asked to.

    A step is named by its limit or its command, a remote forecast also by its place.
    """

    def __init__(self, *failing: str) -> None:
        self.ran: list[str] = []
        self._failing = failing

    def __call__(self, *args: str, limit: str | None = None) -> bool:
        self.ran.append(" ".join(args))
        names = {limit or args[0]} | ({args[-1]} if limit == "remote" else set())
        return names.isdisjoint(self._failing)


def _stored(*rows: tuple[str, datetime]) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "model": pd.Series([model for model, _ in rows], dtype=str),
            "created_at": pd.to_datetime([made for _, made in rows], utc=True),
        }
    )


@dataclass
class World:
    """The time of a run and what the database holds."""

    now: datetime = NOON
    forecasts: dict[date, pd.DataFrame] = field(default_factory=dict)
    priced: tuple[date, ...] = ()
    runs: tuple[StoredRun, ...] = ()


def _stored_run(fallback: bool) -> StoredRun:
    return StoredRun(1, TOMORROW, issue_time(TOMORROW), NOON, fallback)


def _run(  # noqa: PLR0913
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    job: str,
    steps: Steps,
    world: World,
    *,
    on: tuple[ForecastOn, ...] = ("local",),
) -> list[str]:
    monkeypatch.setattr(daily, "run_step", steps)
    monkeypatch.setattr(daily, "connect", lambda _: nullcontext())
    monkeypatch.setattr(daily, "read_forecasts", lambda _, day: world.forecasts.get(day, _stored()))

    monkeypatch.setattr(daily, "read_runs", lambda _, __: list(world.runs))

    def prices(_: object, start: date, __: date) -> pd.Series:
        index = intervals(start) if start in world.priced else pd.DatetimeIndex([], tz=UTC)
        return pd.Series(1.0, index=index)

    monkeypatch.setattr(daily, "actual_prices", prices)
    settings = Settings(data_dir=tmp_path / "data", export_dir=tmp_path / "export", forecast_on=on)
    return daily.run_daily(settings, job, now=world.now)


def test_a_failed_ingest_and_forecast_still_export(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    steps = Steps("ingest", "forecast")
    assert _run(monkeypatch, tmp_path, "forecast", steps, World()) == ["ingest", "forecast"]
    assert steps.ran == [
        "ingest --source all --start 2026-12-22 --end 2026-12-30",
        "forecast --day 2026-12-29 --model average_full --on local",
        "forecast --day 2026-12-29 --model average_full --naive",
        f"export --output {tmp_path / 'export'}",
    ]


@pytest.mark.parametrize(
    ("failing", "runs", "naive", "failed"),
    [
        # A killed step stored nothing: the naive forecast is made in a step of its own.
        (("forecast",), (), True, ["forecast"]),
        (("forecast", "naive"), (), True, ["forecast", "naive forecast"]),
        # Something is stored (the step was refused, or an earlier run): nothing to add.
        (("forecast",), (False,), False, ["forecast"]),
        (("forecast",), (True,), False, ["forecast"]),
        ((), (), False, []),
    ],
)
def test_a_forecast_step_that_stored_nothing_is_followed_by_the_naive_one(  # noqa: PLR0913, PLR0917
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    failing: tuple[str, ...],
    runs: tuple[bool, ...],
    naive: bool,
    failed: list[str],
) -> None:
    steps = Steps(*failing)
    world = World(runs=tuple(_stored_run(fallback) for fallback in runs))
    assert _run(monkeypatch, tmp_path, "forecast", steps, world) == failed
    assert any(step.endswith("--naive") for step in steps.ran) is naive
    assert steps.ran[-1].startswith("export")


@pytest.mark.parametrize(
    ("failing", "expected", "failed"),
    [
        ((), ["--on colab"], []),
        # A remote failure followed by a local success is not a failed job.
        (("remote",), ["--on colab", "--on local"], []),
        (("remote", "forecast"), ["--on colab", "--on local", "--naive"], ["forecast"]),
    ],
)
@pytest.mark.parametrize("job", ["forecast", "catch-up"])
def test_a_remote_forecast_that_fails_is_made_on_this_machine_then_naive(  # noqa: PLR0913, PLR0917
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    job: str,
    failing: tuple[str, ...],
    expected: list[str],
    failed: list[str],
) -> None:
    caplog.set_level(logging.WARNING)
    steps = Steps(*failing)
    assert _run(monkeypatch, tmp_path, job, steps, World(), on=("colab",)) == failed
    forecast = "forecast --day 2026-12-29 --model average_full "
    assert [step for step in steps.ran if step.startswith("forecast")] == [
        forecast + how for how in expected
    ]
    assert ("the forecast on colab failed" in caplog.text) is bool(failing)


@pytest.mark.parametrize(
    ("failing", "expected"),
    [
        ((), ["colab"]),
        (("colab",), ["colab", "desktop"]),
        (("colab", "desktop"), ["colab", "desktop", "local"]),
    ],
)
def test_the_places_of_a_forecast_are_tried_in_order(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, failing: tuple[str, ...], expected: list[str]
) -> None:
    steps = Steps(*failing)
    failed = _run(monkeypatch, tmp_path, "forecast", steps, World(), on=("colab", "desktop"))
    assert failed == []
    tried = [step.split()[-1] for step in steps.ran if step.startswith("forecast")]
    assert tried == expected


def test_the_time_limits_leave_room_for_the_naive_forecast_before_the_gate() -> None:
    window = (admie.gate_closure(TOMORROW) - issue_time(TOMORROW)).total_seconds()
    # The margin is for the 09:45 ingest, which may still hold the lock at 10:00.
    steps = ("ingest", "remote", "remote", "forecast", "naive")
    needed = sum(daily.TIMEOUTS[step] for step in steps)
    assert needed + 900 <= window
    # Both calls of a remote forecast can time out within the limit of its step.
    assert daily.TIMEOUTS["remote"] >= 2 * (remote.CALL_TIMEOUT + remote.STOP_TIMEOUT)


def test_only_the_scheduled_model_says_whether_a_day_has_its_forecast(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    asked: list[str] = []
    monkeypatch.setattr(daily, "connect", lambda _: nullcontext())
    monkeypatch.setattr(daily, "read_runs", lambda _, model: asked.append(model) or [])
    assert daily._stored_run(Settings(data_dir=tmp_path), TOMORROW) is None
    assert asked == ["average_full"]


LATE = datetime(2026, 12, 28, 15, 0, tzinfo=UTC)  # 17:00 Athens, after the gate closure


@pytest.mark.parametrize(
    ("now", "runs", "forecasts"),
    [
        # 09:59 Athens: not due.
        (datetime(2026, 12, 28, 7, 59, tzinfo=UTC), (), False),
        (NOON, (), True),
        (NOON, (False,), False),
        # A fallback is tried again while the new forecast can still be live.
        (NOON, (True,), True),
        (LATE, (True,), False),
        # After the gate a missing forecast is still made (it is stored as not live).
        (LATE, (), True),
        (LATE, (False,), False),
    ],
)
def test_catch_up_forecasts_a_due_day_without_a_good_forecast(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    now: datetime,
    runs: tuple[bool, ...],
    forecasts: bool,
) -> None:
    steps = Steps()
    world = World(now, runs=tuple(_stored_run(fallback) for fallback in runs))
    assert _run(monkeypatch, tmp_path, "catch-up", steps, world) == []
    assert any(step.startswith("forecast") for step in steps.ran) is forecasts
    assert bool(steps.ran) is forecasts


def test_score_takes_the_live_days_whose_prices_are_out(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    live = datetime(2026, 12, 25, 8, 0, tzinfo=UTC)
    late = datetime(2026, 12, 29, 8, 0, tzinfo=UTC)
    forecasts = {
        date(2026, 12, 26): _stored(("average_full", live)),
        date(2026, 12, 27): _stored(("average_full", late)),
        date(2026, 12, 28): _stored(("average_full", live)),
        TOMORROW: _stored(("average_full", live)),
    }
    steps = Steps()
    priced = (date(2026, 12, 26), date(2026, 12, 27))
    failed = _run(monkeypatch, tmp_path, "score", steps, World(NOON, forecasts, priced))
    # Today's prices are overdue. Tomorrow's are just not out yet.
    assert failed == ["score 2026-12-28"]
    assert [step for step in steps.ran if step.startswith("score")] == ["score --day 2026-12-26"]
    assert steps.ran[-1].startswith("export")


def test_a_step_is_a_process_whose_failure_and_time_limit_are_reported(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.ERROR)
    # No --day: the command line refuses it.
    assert not daily.run_step("score")
    assert "failed with exit status 2" in caplog.text
    monkeypatch.setitem(daily.TIMEOUTS, "score", 0.01)
    assert not daily.run_step("score")
    assert "ran out of time" in caplog.text


def test_the_crontab_runs_known_jobs() -> None:
    lines = (REPO_ROOT / "deploy" / "crontab").read_text().splitlines()
    commands = [line.split()[5:] for line in lines if line[:1].isdigit()]
    assert commands
    assert all(command[:2] == ["epp", "daily"] for command in commands)
    assert {command[2] for command in commands} == set(daily.JOBS)


def test_a_killed_step_takes_its_children_with_it(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    marker = tmp_path / "pid"
    fake = tmp_path / "python"
    fake.write_text(f"#!/bin/sh\nsleep 30 &\necho $! > {marker}\nsleep 30\n")
    fake.chmod(0o755)
    monkeypatch.setattr(sys, "executable", str(fake))
    monkeypatch.setitem(daily.TIMEOUTS, "score", 1)
    assert not daily.run_step("score")
    child = Path(f"/proc/{int(marker.read_text())}/status")
    deadline = time.monotonic() + 5
    # Killed, it may stay a zombie until its new parent reaps it.
    while child.exists() and "State:\tZ" not in child.read_text():
        assert time.monotonic() < deadline, f"process {os.getpid()} left a child running"
        time.sleep(0.05)
