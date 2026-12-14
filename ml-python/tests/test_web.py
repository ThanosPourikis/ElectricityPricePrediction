import pytest
import requests
import responses
from requests.adapters import HTTPAdapter

from epp.ingest.web import RETRY_STATUSES, TIMEOUT, USER_AGENT, FetchError, get, make_session


def test_session_retries_transient_failures_and_names_the_project() -> None:
    session = make_session()
    adapter = session.get_adapter("https://example.invalid")
    assert isinstance(adapter, HTTPAdapter)
    retry = adapter.max_retries
    assert retry.total == 5
    assert set(retry.status_forcelist) == set(RETRY_STATUSES) >= {429, 503}
    assert session.headers["User-Agent"] == USER_AGENT
    assert "epp" in USER_AGENT


@responses.activate
def test_get_sends_the_timeout() -> None:
    responses.get("https://example.invalid/a", body="ok")
    assert get(make_session(), "https://example.invalid/a").text == "ok"
    assert responses.calls[0].request.req_kwargs["timeout"] == TIMEOUT  # type: ignore[attr-defined]


@responses.activate
def test_error_statuses_are_fetch_errors_with_the_response() -> None:
    responses.get("https://example.invalid/a", status=404, body="gone")
    with pytest.raises(FetchError, match="404") as excinfo:
        get(make_session(), "https://example.invalid/a")
    assert excinfo.value.response is not None
    assert excinfo.value.response.text == "gone"


@responses.activate
def test_connection_errors_become_fetch_errors() -> None:
    responses.get("https://example.invalid/a", body=requests.ConnectionError("refused"))
    with pytest.raises(FetchError, match="refused"):
        get(make_session(), "https://example.invalid/a")
