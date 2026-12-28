"""The daily run: which steps run, for which days, and what a failed one leaves running."""

import logging
from contextlib import nullcontext
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path

import pandas as pd
import pytest
from helpers import REPO_ROOT

from epp.config import Settings
from epp.jobs import daily
from epp.slots import intervals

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
    """Stands in for ``run_step``: records the steps and fails the ones asked to."""

    def __init__(self, *failing: str) -> None:
        self.ran: list[str] = []
        self._failing = failing

    def __call__(self, *args: str) -> bool:
        self.ran.append(" ".join(args))
        return args[0] not in self._failing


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


def _run(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, job: str, steps: Steps, world: World
) -> list[str]:
    monkeypatch.setattr(daily, "run_step", steps)
    monkeypatch.setattr(daily, "connect", lambda _: nullcontext())
    monkeypatch.setattr(daily, "read_forecasts", lambda _, day: world.forecasts.get(day, _stored()))

    def prices(_: object, start: date, __: date) -> pd.Series:
        index = intervals(start) if start in world.priced else pd.DatetimeIndex([], tz=UTC)
        return pd.Series(1.0, index=index)

    monkeypatch.setattr(daily, "actual_prices", prices)
    settings = Settings(data_dir=tmp_path / "data", export_dir=tmp_path / "export")
    return daily.run_daily(settings, job, now=world.now)


def test_a_failed_ingest_and_forecast_still_export(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    steps = Steps("ingest", "forecast")
    assert _run(monkeypatch, tmp_path, "forecast", steps, World()) == ["ingest", "forecast"]
    assert steps.ran == [
        "ingest --source all --start 2026-12-22 --end 2026-12-30",
        "forecast --day 2026-12-29 --model average_full",
        f"export --output {tmp_path / 'export'}",
    ]


@pytest.mark.parametrize(
    ("now", "stored", "forecasts"),
    [
        # 09:59 Athens: not due.
        (datetime(2026, 12, 28, 7, 59, tzinfo=UTC), (), False),
        (NOON, (), True),
        # Another model is stored, the scheduled one is not.
        (NOON, (("chronos", NOON),), True),
        (NOON, (("average_full", NOON),), False),
        # After the gate a missing forecast is still made (it is stored as not live).
        (datetime(2026, 12, 28, 15, 0, tzinfo=UTC), (), True),
        (datetime(2026, 12, 28, 15, 0, tzinfo=UTC), (("average_full", NOON),), False),
    ],
)
def test_catch_up_forecasts_only_a_due_and_missing_day(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    now: datetime,
    stored: tuple[tuple[str, datetime], ...],
    forecasts: bool,
) -> None:
    steps = Steps()
    world = World(now, {TOMORROW: _stored(*stored)})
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
