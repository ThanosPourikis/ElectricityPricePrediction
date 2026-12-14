"""One HTTP session factory for all sources: timeouts, retries and a User-Agent."""

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from epp.errors import EppError

USER_AGENT = "epp-electricity-price-prediction/0.1 (open source research project)"
# Connect and read timeouts in seconds. The yearly HEnEx archives are large, so reads are long.
TIMEOUT = (10, 120)
RETRY_STATUSES = (429, 500, 502, 503, 504)


class FetchError(EppError):
    """A request failed after the retries, or was answered with an error status.

    ``response`` is the error answer, if there was one.
    """

    def __init__(self, message: str, response: requests.Response | None = None) -> None:
        super().__init__(message)
        self.response = response


def make_session() -> requests.Session:
    """Return a session that retries connection errors and 429 and 5xx answers with backoff."""
    retry = Retry(
        total=5,
        backoff_factor=2,
        status_forcelist=RETRY_STATUSES,
        allowed_methods=frozenset({"GET"}),
    )
    session = requests.Session()
    session.headers["User-Agent"] = USER_AGENT
    session.mount("https://", HTTPAdapter(max_retries=retry))
    return session


def get(
    session: requests.Session, url: str, params: dict[str, str | int] | None = None
) -> requests.Response:
    """GET ``url`` with the shared timeout. Raises ``FetchError`` unless the answer is a success."""
    try:
        response = session.get(url, params=params, timeout=TIMEOUT)
        response.raise_for_status()
    except requests.RequestException as exc:
        msg = f"request to {url} failed: {type(exc).__name__}: {exc}"
        raise FetchError(msg, exc.response) from exc
    return response
