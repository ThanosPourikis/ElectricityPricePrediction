"""Request budgets per host. A fake clock and pause stand in for real time."""

from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import pytest
from pyrate_limiter import Duration, Rate

from epp.ingest import ratelimit
from epp.ingest.openmeteo import CALLS_PER_REQUEST
from epp.ingest.ratelimit import HOST_RATES, HostLimits, RateBudgetExhaustedError

START = datetime(2026, 12, 14, 12, tzinfo=UTC)


class FakeTime:
    """A clock in milliseconds that only moves when told to, or when ``pause`` is called."""

    def __init__(self) -> None:
        self.ms = int(START.timestamp() * 1000)
        self.pauses: list[float] = []

    def __call__(self) -> int:
        return self.ms

    def pause(self, seconds: float) -> None:
        self.pauses.append(seconds)
        self.ms += int(seconds * 1000) + 1


def _limits(tmp_path: Path, time: FakeTime) -> HostLimits:
    return HostLimits(tmp_path / "limits.sqlite", clock=time, pause=time.pause)


def _rates(host: str) -> list[tuple[int, int]]:
    return [(rate.limit, rate.interval) for rate in HOST_RATES[host]]


def test_budgets_per_host() -> None:
    minute, hour, day = Duration.MINUTE.value, Duration.HOUR.value, Duration.DAY.value
    second = Duration.SECOND.value
    assert _rates("single-runs-api.open-meteo.com") == [(480, minute), (4000, hour), (8000, day)]
    assert _rates("www.admie.gr") == [(1, 3 * second)]
    assert _rates("www.enexgroup.gr") == [(1, second)]


def test_a_short_budget_blocks_until_it_is_free(tmp_path: Path) -> None:
    time = FakeTime()
    with closing(_limits(tmp_path, time)) as limits:
        limits.acquire("www.enexgroup.gr")
        limits.acquire("www.enexgroup.gr")
    assert len(time.pauses) == 1
    assert 1 <= time.pauses[0] < 1.1


def test_open_meteo_requests_count_one_call_per_location(tmp_path: Path) -> None:
    time = FakeTime()
    host = "single-runs-api.open-meteo.com"
    with closing(_limits(tmp_path, time)) as limits:
        for _ in range(480 // CALLS_PER_REQUEST):
            limits.acquire(host, CALLS_PER_REQUEST)
        assert time.pauses == []
        limits.acquire(host, CALLS_PER_REQUEST)
    assert len(time.pauses) == 1
    assert 60 <= time.pauses[0] < 61


def test_admie_requests_are_three_seconds_apart(tmp_path: Path) -> None:
    time = FakeTime()
    with closing(_limits(tmp_path, time)) as limits:
        limits.acquire("www.admie.gr")
        limits.acquire("www.admie.gr")
    assert len(time.pauses) == 1
    assert 3 <= time.pauses[0] < 3.1


def test_an_exhausted_hour_budget_stops_with_the_time_it_is_free(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ratelimit, "HOST_RATES", {"www.admie.gr": [Rate(1200, Duration.HOUR)]})
    time = FakeTime()
    with closing(_limits(tmp_path, time)) as limits:
        for _ in range(1200):
            limits.acquire("www.admie.gr")
            time.ms += 1100
        with pytest.raises(RateBudgetExhaustedError) as excinfo:
            limits.acquire("www.admie.gr")
    assert time.pauses == []
    assert str(excinfo.value) == (
        "www.admie.gr: the budget of 1200 calls per 1:00:00 is used up, "
        "free again at 2026-12-14 13:00 UTC"
    )


def test_budgets_hold_across_processes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ratelimit, "HOST_RATES", {"www.admie.gr": [Rate(2, Duration.HOUR)]})
    time = FakeTime()
    with closing(_limits(tmp_path, time)) as first:
        first.acquire("www.admie.gr", 2)
    with (
        closing(_limits(tmp_path, time)) as second,
        pytest.raises(RateBudgetExhaustedError, match="2 calls"),
    ):
        second.acquire("www.admie.gr")


def test_a_host_without_a_budget_is_not_limited(tmp_path: Path) -> None:
    time = FakeTime()
    with closing(_limits(tmp_path, time)) as limits:
        for _ in range(5):
            limits.acquire("example.invalid")
    assert time.pauses == []
