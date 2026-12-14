"""HTTP fetching shared by the API clients: timeout, rate limit and retries.

Secret query parameters are passed separately from the public ones, and only the public ones
ever reach a log line or an exception message.
"""

import logging
import time
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Final
from urllib.parse import urlencode

import httpx
from tenacity import (
    RetryCallState,
    Retrying,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential_jitter,
)

from epp.errors import EppError

logger = logging.getLogger(__name__)

TIMEOUT_SECONDS: Final = 30.0
MAX_ATTEMPTS: Final = 5
BACKOFF_INITIAL_SECONDS: Final = 1.0
BACKOFF_MAX_SECONDS: Final = 60.0
# A server asking for a longer pause than this is treated as asking for this long.
RETRY_AFTER_CAP_SECONDS: Final = 300.0
TOO_MANY_REQUESTS: Final = 429
SERVER_ERROR_FIRST: Final = 500


class HttpFetchError(EppError):
    """A request failed for good. The message never contains secret parameters."""


class RetryableFetchError(HttpFetchError):
    """A request failed in a way worth retrying: transport error, 429 or 5xx."""

    def __init__(self, message: str, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


def _parse_retry_after(value: str | None) -> float | None:
    if value is None:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        moment = parsedate_to_datetime(value)
    except TypeError, ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return max(0.0, (moment - datetime.now(UTC)).total_seconds())


def _wait(state: RetryCallState) -> float:
    backoff = wait_exponential_jitter(initial=BACKOFF_INITIAL_SECONDS, max=BACKOFF_MAX_SECONDS)(
        state
    )
    outcome = state.outcome
    error = outcome.exception() if outcome is not None else None
    if isinstance(error, RetryableFetchError) and error.retry_after is not None:
        return min(error.retry_after, RETRY_AFTER_CAP_SECONDS)
    return backoff


class RateLimiter:
    """Spaces calls at least ``1 / max_per_second`` seconds apart."""

    def __init__(
        self,
        max_per_second: float,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._interval = 1.0 / max_per_second
        self._clock = clock
        self._sleep = sleep
        self._next_allowed = 0.0

    def wait(self) -> None:
        """Block until the next call is allowed."""
        now = self._clock()
        if now < self._next_allowed:
            self._sleep(self._next_allowed - now)
            now = self._next_allowed
        self._next_allowed = now + self._interval


class Fetcher:
    """GET requests with a timeout, a rate limit and retries on 429, 5xx and transport errors."""

    def __init__(
        self,
        *,
        max_per_second: float,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        # httpx logs every request URL at INFO, which would include secret parameters.
        for name in ("httpx", "httpcore"):
            logging.getLogger(name).setLevel(logging.WARNING)
        self._client = httpx.Client(timeout=TIMEOUT_SECONDS, transport=transport)
        self._limiter = RateLimiter(max_per_second, clock=clock, sleep=sleep)
        self._sleep = sleep

    def close(self) -> None:
        """Close the underlying HTTP client."""
        self._client.close()

    def get(
        self,
        url: str,
        params: Mapping[str, str],
        secret_params: Mapping[str, str] | None = None,
    ) -> httpx.Response:
        """GET ``url``. Return the response for any status other than 429 and 5xx.

        Raises ``RetryableFetchError`` once the attempts are used up.
        """
        description = f"GET {url}?{urlencode(params)}"
        retrying = Retrying(
            stop=stop_after_attempt(MAX_ATTEMPTS),
            wait=_wait,
            retry=retry_if_exception_type(RetryableFetchError),
            sleep=self._sleep,
            reraise=True,
        )
        return retrying(self._attempt, url, params, secret_params or {}, description)

    def _attempt(
        self,
        url: str,
        params: Mapping[str, str],
        secret_params: Mapping[str, str],
        description: str,
    ) -> httpx.Response:
        self._limiter.wait()
        logger.info("%s", description)
        try:
            response = self._client.get(url, params={**params, **secret_params})
        except httpx.TransportError as exc:
            # Not chained: the original message may repeat the full URL.
            message = f"{description} failed: {type(exc).__name__}"
            raise RetryableFetchError(message) from None
        status = response.status_code
        if status == TOO_MANY_REQUESTS or status >= SERVER_ERROR_FIRST:
            retry_after = _parse_retry_after(response.headers.get("Retry-After"))
            message = f"{description} failed: HTTP {status}"
            logger.warning("%s", message)
            raise RetryableFetchError(message, retry_after)
        return response
