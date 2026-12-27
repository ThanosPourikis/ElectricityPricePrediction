"""One HTTP session factory for all sources: timeouts, retries, rate limits and a User-Agent."""

import logging
from time import sleep
from typing import override
from urllib.parse import urlsplit

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from epp.errors import EppError
from epp.ingest.ratelimit import MAX_WAIT, HostLimits, RateBudgetExhaustedError

logger = logging.getLogger(__name__)

USER_AGENT = "epp-electricity-price-prediction/0.1 (open source research project)"
# Connect and read timeouts in seconds. The yearly HEnEx archives are large, so reads are long.
TIMEOUT = (10, 120)
# HTTP 429 is not here: ``get`` answers it itself, honouring ``Retry-After`` up to ``MAX_WAIT``.
RETRY_STATUSES = (500, 502, 503, 504)
# Requests made for one ``get`` while the server answers HTTP 429 with a short ``Retry-After``.
THROTTLE_ATTEMPTS = 3
# Wait after an HTTP 429 answer without a usable ``Retry-After``, in seconds.
DEFAULT_RETRY_AFTER = 60


class FetchError(EppError):
    """A request failed after the retries, or was answered with an error status.

    ``response`` is the error answer, if there was one.
    """

    def __init__(self, message: str, response: requests.Response | None = None) -> None:
        super().__init__(message)
        self.response = response


class LimitedSession(requests.Session):
    """A session whose requests are counted against ``limits`` (none: not limited)."""

    def __init__(self, limits: HostLimits | None = None) -> None:
        super().__init__()
        self.limits = limits

    @override
    def close(self) -> None:
        super().close()
        if self.limits is not None:
            self.limits.close()


def make_session(limits: HostLimits | None = None) -> LimitedSession:
    """Return a session that retries connection errors and 5xx answers with backoff."""
    retry = Retry(
        total=5,
        backoff_factor=2,
        status_forcelist=RETRY_STATUSES,
        allowed_methods=frozenset({"GET"}),
        # urllib3 would sleep any ``Retry-After`` out; ``get`` caps it and stops instead.
        respect_retry_after_header=False,
    )
    session = LimitedSession(limits)
    session.headers["User-Agent"] = USER_AGENT
    session.mount("https://", HTTPAdapter(max_retries=retry))
    return session


def _retry_after(response: requests.Response) -> int:
    """Return the seconds the answer asks to wait, ``DEFAULT_RETRY_AFTER`` if it names none."""
    try:
        return int(response.headers["Retry-After"])
    except KeyError, ValueError:
        return DEFAULT_RETRY_AFTER


def _send(
    session: LimitedSession, url: str, params: dict[str, str | int] | None, weight: int
) -> requests.Response:
    """GET ``url`` within the host's budgets. Waits out a short HTTP 429, stops on a long one."""
    host = urlsplit(url).hostname or ""
    attempt = 1
    while True:
        if session.limits is not None:
            session.limits.acquire(host, weight)
        response = session.get(url, params=params, timeout=TIMEOUT)
        if response.status_code != requests.codes.too_many_requests or attempt == THROTTLE_ATTEMPTS:
            return response
        wait = _retry_after(response)
        if wait > MAX_WAIT.total_seconds():
            msg = f"{host} answered HTTP 429 and asks to wait {wait} s"
            raise RateBudgetExhaustedError(msg)
        logger.warning("%s answered HTTP 429, waiting %d s", host, wait)
        sleep(wait)
        attempt += 1


def get(
    session: LimitedSession,
    url: str,
    params: dict[str, str | int] | None = None,
    *,
    weight: int = 1,
) -> requests.Response:
    """GET ``url`` with the shared timeout, counting ``weight`` calls against the host's budgets.

    Raises ``FetchError`` unless the answer is a success and ``RateBudgetExhaustedError`` if the
    budget is used up for longer than ``MAX_WAIT``.
    """
    try:
        response = _send(session, url, params, weight)
        response.raise_for_status()
    except requests.RequestException as exc:
        msg = f"request to {url} failed: {type(exc).__name__}: {exc}"
        raise FetchError(msg, exc.response) from exc
    return response
