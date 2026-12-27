from pathlib import Path

import pytest
import requests
import responses
from requests.adapters import HTTPAdapter

from epp.ingest import web
from epp.ingest.ratelimit import HostLimits, RateBudgetExhaustedError
from epp.ingest.web import RETRY_STATUSES, TIMEOUT, USER_AGENT, FetchError, get, make_session


def test_session_retries_transient_failures_and_names_the_project() -> None:
    session = make_session()
    adapter = session.get_adapter("https://example.invalid")
    assert isinstance(adapter, HTTPAdapter)
    retry = adapter.max_retries
    assert retry.total == 5
    assert set(retry.status_forcelist) == set(RETRY_STATUSES) >= {500, 503}
    assert 429 not in RETRY_STATUSES  # ``get`` answers HTTP 429 itself
    assert retry.respect_retry_after_header is False
    assert session.headers["User-Agent"] == USER_AGENT
    assert "epp" in USER_AGENT


@responses.activate
def test_get_sends_the_timeout() -> None:
    responses.get("https://example.invalid/a", body="ok")
    assert get(make_session(), "https://example.invalid/a").text == "ok"
    request = responses.calls[0].request
    # responses adds the attribute to the request it records.
    assert request.req_kwargs["timeout"] == TIMEOUT  # ty: ignore[missing-attribute]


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


URL = "https://www.admie.gr/a"


@responses.activate
def test_short_retry_after_is_waited_out(monkeypatch: pytest.MonkeyPatch) -> None:
    waits: list[int] = []
    monkeypatch.setattr(web, "sleep", waits.append)
    responses.get(URL, status=429, headers={"Retry-After": "5"})
    responses.get(URL, body="ok")
    assert get(make_session(), URL).text == "ok"
    assert waits == [5]


@responses.activate
def test_long_retry_after_stops_the_run(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(web, "sleep", lambda _seconds: pytest.fail("must not sleep"))
    responses.get(URL, status=429, headers={"Retry-After": "699"})
    with pytest.raises(RateBudgetExhaustedError, match=r"www.admie.gr answered HTTP 429.*699 s"):
        get(make_session(), URL)
    assert len(responses.calls) == 1


@responses.activate
def test_429_without_retry_after_waits_the_default(monkeypatch: pytest.MonkeyPatch) -> None:
    waits: list[int] = []
    monkeypatch.setattr(web, "sleep", waits.append)
    responses.get(URL, status=429)
    responses.get(URL, body="ok")
    get(make_session(), URL)
    assert waits == [web.DEFAULT_RETRY_AFTER]


@responses.activate
def test_429_that_does_not_end_is_a_fetch_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(web, "sleep", lambda _seconds: None)
    responses.get(URL, status=429, headers={"Retry-After": "1"})
    with pytest.raises(FetchError, match="429"):
        get(make_session(), URL)
    assert len(responses.calls) == web.THROTTLE_ATTEMPTS


@responses.activate
def test_get_counts_the_weight_against_the_host(tmp_path: Path) -> None:
    now = 1_800_000_000_000
    limits = HostLimits(tmp_path / "limits.sqlite", clock=lambda: now, pause=lambda _s: None)
    url = "https://single-runs-api.open-meteo.com/a"
    responses.get(url, body="ok")
    with make_session(limits) as session:
        get(session, url, weight=3)
        assert limits._buckets["single-runs-api.open-meteo.com"].count() == 3
