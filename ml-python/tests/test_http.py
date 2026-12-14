import httpx
import pytest

from epp.ingest.http import MAX_ATTEMPTS, Fetcher, HttpFetchError, RateLimiter


def _fetcher(transport: httpx.MockTransport, sleeps: list[float]) -> Fetcher:
    return Fetcher(max_per_second=1000.0, transport=transport, sleep=sleeps.append)


def test_retries_503_then_succeeds() -> None:
    answers = iter([503, 200])
    sleeps: list[float] = []
    fetcher = _fetcher(httpx.MockTransport(lambda _r: httpx.Response(next(answers))), sleeps)
    assert fetcher.get("https://example.invalid/a", {}).status_code == 200
    assert len(sleeps) >= 1


def test_429_honours_retry_after() -> None:
    answers = iter([httpx.Response(429, headers={"Retry-After": "7"}), httpx.Response(200)])
    sleeps: list[float] = []
    fetcher = _fetcher(httpx.MockTransport(lambda _r: next(answers)), sleeps)
    fetcher.get("https://example.invalid/a", {})
    assert 7.0 in sleeps


def test_retry_after_is_capped() -> None:
    answers = iter([httpx.Response(429, headers={"Retry-After": "99999"}), httpx.Response(200)])
    sleeps: list[float] = []
    fetcher = _fetcher(httpx.MockTransport(lambda _r: next(answers)), sleeps)
    fetcher.get("https://example.invalid/a", {})
    assert max(sleeps) == 300.0


def test_retry_after_http_date_is_accepted() -> None:
    headers = {"Retry-After": "Wed, 21 Oct 2015 07:28:00 GMT"}
    answers = iter([httpx.Response(429, headers=headers), httpx.Response(200)])
    fetcher = _fetcher(httpx.MockTransport(lambda _r: next(answers)), [])
    assert fetcher.get("https://example.invalid/a", {}).status_code == 200


def test_gives_up_after_five_attempts() -> None:
    calls = 0

    def handler(_r: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(500)

    fetcher = _fetcher(httpx.MockTransport(handler), [])
    with pytest.raises(HttpFetchError, match="HTTP 500"):
        fetcher.get("https://example.invalid/a", {})
    assert calls == MAX_ATTEMPTS == 5


def test_client_errors_are_returned_not_retried() -> None:
    calls = 0

    def handler(_r: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(400)

    fetcher = _fetcher(httpx.MockTransport(handler), [])
    assert fetcher.get("https://example.invalid/a", {}).status_code == 400
    assert calls == 1


def test_transport_errors_are_retried() -> None:
    calls = 0

    def handler(_r: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls < 3:
            raise httpx.ReadTimeout("slow")
        return httpx.Response(200)

    fetcher = _fetcher(httpx.MockTransport(handler), [])
    assert fetcher.get("https://example.invalid/a", {}).status_code == 200
    assert calls == 3


def test_rate_limiter_spaces_calls() -> None:
    now = 0.0
    sleeps: list[float] = []

    def sleep(seconds: float) -> None:
        nonlocal now
        sleeps.append(seconds)
        now += seconds

    limiter = RateLimiter(4.0, clock=lambda: now, sleep=sleep)
    for _ in range(5):
        limiter.wait()
    assert sleeps == [0.25, 0.25, 0.25, 0.25]
    now += 10
    limiter.wait()
    assert len(sleeps) == 4
