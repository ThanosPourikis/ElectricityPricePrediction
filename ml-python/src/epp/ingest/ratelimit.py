"""Client-side request budgets per host, kept in SQLite so they hold across runs.

The counting, the sliding windows and the SQLite storage are ``pyrate-limiter``'s. A budget used up
for a short while blocks the caller; one that stays used up for longer than ``MAX_WAIT`` (an hour
or day budget) raises ``RateBudgetExhaustedError``, so a run stops cleanly after it wrote what it
had fetched and a rerun continues once the budget is free again.
"""

import logging
import re
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from time import sleep, time_ns
from typing import Final, cast

from pyrate_limiter import Duration, Rate, SQLiteBucket
from pyrate_limiter.abstracts import RateItem

from epp.errors import EppError

logger = logging.getLogger(__name__)

# Budgets per host, in calls. Each list is ordered from the shortest window to the longest.
HOST_RATES: Final = {
    # About 80% of the free limits (600 a minute, 5,000 an hour, 10,000 a day), from
    # https://open-meteo.com/en/pricing. A request counts as one call per location, see
    # ``openmeteo.CALLS_PER_REQUEST``.
    "single-runs-api.open-meteo.com": [
        Rate(480, Duration.MINUTE),
        Rate(4000, Duration.HOUR),
        Rate(8000, Duration.DAY),
    ],
    # ADMIE documents no limit. Its firewall blocked this client (HTTP 403, then refused
    # connections) after about 170 downloads in quick succession on 2026-12-14.
    "www.admie.gr": [Rate(1, Duration.SECOND), Rate(1200, Duration.HOUR)],
    # HEnEx documents no limit either.
    "www.enexgroup.gr": [Rate(1, Duration.SECOND)],
}
# The longest wait a run sits out, for a budget or a 429 answer. A longer one is a stop.
MAX_WAIT: Final = timedelta(seconds=120)


class RateBudgetExhaustedError(EppError):
    """A request budget is used up for longer than ``MAX_WAIT``."""


def _now_ms() -> int:
    return time_ns() // 1_000_000


class HostLimits:
    """The budgets of ``HOST_RATES``, one SQLite table per host in the file ``db_path``."""

    def __init__(
        self,
        db_path: Path,
        *,
        clock: Callable[[], int] = _now_ms,
        pause: Callable[[float], None] = sleep,
    ) -> None:
        """``clock`` gives milliseconds since the epoch and ``pause`` sleeps for seconds."""
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._clock = clock
        self._pause = pause
        self._buckets: dict[str, SQLiteBucket] = {}
        for host, rates in HOST_RATES.items():
            table = "bucket_" + re.sub(r"\W", "_", host)
            bucket = SQLiteBucket.init_from_file(rates, table=table, db_path=str(db_path))
            bucket.leak(clock())  # drop the calls that left every window
            self._buckets[host] = bucket

    def acquire(self, host: str, weight: int = 1) -> None:
        """Take ``weight`` calls from the budgets of ``host``, waiting if they are used up.

        A host without budgets is not limited. Raises ``RateBudgetExhaustedError`` if the wait
        would be longer than ``MAX_WAIT``.
        """
        bucket = self._buckets.get(host)
        if bucket is None:
            return
        item = RateItem(host, self._clock(), weight)
        while not bucket.put(item):
            rate = cast("Rate", bucket.failing_rate)
            wait_ms = cast("int", bucket.waiting(item))
            if wait_ms > MAX_WAIT / timedelta(milliseconds=1):
                free_at = datetime.fromtimestamp((item.timestamp + wait_ms) / 1000, UTC)
                window = timedelta(milliseconds=rate.interval)
                msg = (
                    f"{host}: the budget of {rate.limit} calls per {window} is used up, "
                    f"free again at {free_at:%Y-%m-%d %H:%M} UTC"
                )
                raise RateBudgetExhaustedError(msg)
            self._pause(wait_ms / 1000)
            item.timestamp = self._clock()

    def close(self) -> None:
        """Close the SQLite connections."""
        for bucket in self._buckets.values():
            bucket.close()  # type: ignore[no-untyped-call]
