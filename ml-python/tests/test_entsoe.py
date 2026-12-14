import itertools
import json
import logging
import re
from datetime import UTC, date, datetime, timedelta

import httpx
import pytest
from helpers import SYNTHETIC
from pydantic import SecretStr

from epp.ingest.entsoe import (
    BASE_URL,
    LOAD_SERIES,
    PRICE_SERIES,
    SOLAR_SERIES,
    WIND_ONSHORE_SERIES,
    EntsoeClient,
    EntsoeError,
    NoDataError,
    ParseError,
    month_chunks,
    parse_document,
)
from epp.ingest.http import HttpFetchError
from epp.timegrid import Point

TOKEN = "supersecret-entsoe-token"  # noqa: S105


def _parse(name: str) -> list[Point]:
    return parse_document((SYNTHETIC / name).read_bytes(), name)


@pytest.mark.parametrize(
    ("name", "count", "resolution", "first"),
    [
        ("price_hourly_day_2025-09-30.xml", 24, 60, datetime(2025, 9, 29, 22, tzinfo=UTC)),
        ("price_quarter_hour_day_2025-10-01.xml", 96, 15, datetime(2025, 9, 30, 22, tzinfo=UTC)),
        ("price_dst_end_2025-10-26.xml", 100, 15, datetime(2025, 10, 25, 22, tzinfo=UTC)),
        ("price_dst_start_2026-03-29.xml", 92, 15, datetime(2026, 3, 28, 23, tzinfo=UTC)),
        ("load_dst_start_2026-03-29.xml", 23, 60, datetime(2026, 3, 28, 23, tzinfo=UTC)),
        ("solar_dst_start_2026-03-29.xml", 46, 30, datetime(2026, 3, 28, 23, tzinfo=UTC)),
        ("wind_onshore_dst_start_2026-03-29.xml", 23, 60, datetime(2026, 3, 28, 23, tzinfo=UTC)),
    ],
)
def test_fixture_documents(name: str, count: int, resolution: int, first: datetime) -> None:
    points = _parse(name)
    assert len(points) == count
    assert {p.resolution_minutes for p in points} == {resolution}
    assert points[0].ts_utc == first
    steps = {b.ts_utc - a.ts_utc for a, b in itertools.pairwise(points)}
    assert steps == {timedelta(minutes=resolution)}


def test_values_are_read() -> None:
    points = _parse("price_hourly_day_2025-09-30.xml")
    assert points[0].value == 80.0
    assert points[1].value == 81.5


def test_a03_omitted_positions_repeat_previous_value() -> None:
    values = [p.value for p in _parse("price_curve_a03_omitted_positions_2025-09-30.xml")]
    assert values == [
        *[100.0, 101.0, 102.0, 102.0, 102.0, 102.0],
        *[110.0, 111.0, 111.0, 111.0, 111.0, 111.0, 111.0, 111.0],
        *[120.0] * 10,
    ]


def test_no_data_acknowledgement() -> None:
    with pytest.raises(NoDataError, match="my query") as excinfo:
        parse_document((SYNTHETIC / "no_data_acknowledgement.xml").read_bytes(), "my query")
    assert excinfo.value.query == "my query"


def test_no_data_text_is_matched_case_insensitively() -> None:
    xml = (SYNTHETIC / "no_data_acknowledgement.xml").read_text()
    with pytest.raises(NoDataError):
        parse_document(xml.replace("No matching data found", "NO MATCHING DATA FOUND"), "q")


def test_other_acknowledgement_is_an_error() -> None:
    document = (SYNTHETIC / "too_large_request_acknowledgement.xml").read_bytes()
    with pytest.raises(EntsoeError, match="code 999: The requested amount of data") as excinfo:
        parse_document(document, "q")
    assert not isinstance(excinfo.value, NoDataError)


def test_no_data_code_alone_is_not_enough() -> None:
    # Code 999 with another reason text is not "no data".
    xml = (SYNTHETIC / "no_data_acknowledgement.xml").read_text()
    xml = xml.replace("No matching data found", "Something else went wrong")
    with pytest.raises(EntsoeError, match="Something else") as excinfo:
        parse_document(xml, "q")
    assert not isinstance(excinfo.value, NoDataError)


def test_repeated_position_is_an_error() -> None:
    xml = _doc().replace("<position>2</position>", "<position>1</position>")
    with pytest.raises(ParseError, match="position 1 is repeated"):
        parse_document(xml, "q")


def test_namespace_is_ignored() -> None:
    xml = (SYNTHETIC / "price_hourly_day_2025-09-30.xml").read_text()
    stripped = xml.replace(' xmlns="urn:iec62325.351:tc57wg16:451-3:publicationdocument:7:3"', "")
    assert len(parse_document(stripped, "q")) == 24


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ("PT60M", "P1D", "unsupported resolution"),
        ("<position>1</position>", "<position>99</position>", "outside 1 to 24"),
        ("2025-09-29T22:00Z</start>\n        <end>2025-09-30T22:00Z", "x</start><end>y", "invalid"),
    ],
)
def test_malformed_documents(old: str, new: str, message: str) -> None:
    xml = (SYNTHETIC / "price_hourly_day_2025-09-30.xml").read_text()
    with pytest.raises(ParseError, match=message):
        parse_document(xml.replace(old, new), "q")


def test_invalid_xml() -> None:
    with pytest.raises(ParseError, match="not valid XML"):
        parse_document("<a>", "q")


def test_entity_expansion_is_refused() -> None:
    bomb = '<?xml version="1.0"?><!DOCTYPE a [<!ENTITY x "y">]><a>&x;</a>'
    with pytest.raises(ParseError, match="refused") as excinfo:
        parse_document(bomb, "q")
    assert excinfo.value.__cause__ is None
    assert excinfo.value.__suppress_context__


def test_month_chunks() -> None:
    assert month_chunks(date(2025, 1, 30), date(2025, 3, 2)) == [
        (date(2025, 1, 30), date(2025, 2, 1)),
        (date(2025, 2, 1), date(2025, 3, 1)),
        (date(2025, 3, 1), date(2025, 3, 2)),
    ]
    assert month_chunks(date(2025, 10, 25), date(2025, 10, 27)) == [
        (date(2025, 10, 25), date(2025, 10, 27))
    ]
    assert month_chunks(date(2025, 12, 31), date(2026, 1, 1)) == [
        (date(2025, 12, 31), date(2026, 1, 1))
    ]


def _client(handler: httpx.MockTransport) -> EntsoeClient:
    return EntsoeClient(SecretStr(TOKEN), transport=handler, sleep=lambda _s: None)


def test_request_parameters() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, content=b"<x/>")

    client = _client(httpx.MockTransport(handler))
    for series in (PRICE_SERIES, LOAD_SERIES, SOLAR_SERIES, WIND_ONSHORE_SERIES):
        client.fetch_raw(series, date(2025, 10, 26), date(2025, 10, 27))
    params = [dict(r.url.params) for r in seen]
    assert all(str(r.url).startswith(BASE_URL) for r in seen)
    assert all(p["securityToken"] == TOKEN for p in params)
    # Brussels day 2025-10-26 runs from 22:00 UTC the day before for 25 hours.
    assert all(p["periodStart"] == "202510252200" for p in params)
    assert all(p["periodEnd"] == "202510262300" for p in params)
    assert params[0]["documentType"] == "A44"
    assert params[0]["in_Domain"] == params[0]["out_Domain"] == "10YGR-HTSO-----Y"
    assert (params[1]["documentType"], params[1]["processType"]) == ("A65", "A01")
    assert params[1]["outBiddingZone_Domain"] == "10YGR-HTSO-----Y"
    assert (params[2]["documentType"], params[2]["psrType"]) == ("A69", "B16")
    assert params[3]["psrType"] == "B19"


def test_non_200_is_an_error_without_token() -> None:
    client = _client(httpx.MockTransport(lambda _r: httpx.Response(401)))
    with pytest.raises(EntsoeError, match="HTTP 401") as excinfo:
        client.fetch_raw(PRICE_SERIES, date(2025, 10, 1), date(2025, 10, 2))
    assert TOKEN not in str(excinfo.value)


def test_token_never_in_logs_exceptions_or_repr(caplog: pytest.LogCaptureFixture) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/boom"):
            raise httpx.ConnectError("x")
        return httpx.Response(503)

    caplog.set_level(logging.DEBUG)
    client = _client(httpx.MockTransport(handler))
    with pytest.raises(HttpFetchError) as excinfo:
        client.fetch_raw(PRICE_SERIES, date(2025, 10, 1), date(2025, 10, 2))
    assert "HTTP 503" in str(excinfo.value)
    assert TOKEN not in str(excinfo.value)
    assert TOKEN not in repr(excinfo.value)
    assert TOKEN not in caplog.text
    assert "securityToken" not in caplog.text
    assert TOKEN not in repr(client)
    assert "httpx" not in {r.name for r in caplog.records if r.levelno < logging.WARNING}


def test_transport_error_message_is_not_chained() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(str(request.url))

    client = _client(httpx.MockTransport(handler))
    with pytest.raises(HttpFetchError, match="ConnectError") as excinfo:
        client.fetch_raw(PRICE_SERIES, date(2025, 10, 1), date(2025, 10, 2))
    assert TOKEN not in str(excinfo.value)
    assert excinfo.value.__cause__ is None
    assert excinfo.value.__suppress_context__
    assert json.dumps(str(excinfo.value)).count(TOKEN) == 0


def _doc() -> str:
    return (SYNTHETIC / "price_hourly_day_2025-09-30.xml").read_text()


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ("<resolution>PT60M</resolution>", "", "no <resolution>"),
        ("<resolution>PT60M</resolution>", "<resolution> </resolution>", "is empty"),
        ("2025-09-29T22:00Z", "2025-09-29T22:00", "no UTC marker"),
        (
            "2025-09-30T22:00Z</end>\n      </timeInterval>",
            "2025-09-30T22:30Z</end></timeInterval>",
            "whole number",
        ),
        ("<price.amount>80.0</price.amount>", "", "has no value"),
    ],
)
def test_more_malformed_documents(old: str, new: str, message: str) -> None:
    xml = _doc()
    assert old in xml
    with pytest.raises(ParseError, match=message):
        parse_document(xml.replace(old, new), "q")


def test_missing_first_position_is_an_error() -> None:
    xml = re.sub(r"<Point>\s*<position>1</position>.*?</Point>", "", _doc(), count=1, flags=re.S)
    with pytest.raises(ParseError, match="first position is missing"):
        parse_document(xml, "q")


def test_document_without_points() -> None:
    with pytest.raises(ParseError, match="holds no points"):
        parse_document("<Publication_MarketDocument/>", "q")


def _fetch_400(name: str) -> EntsoeClient:
    content = (SYNTHETIC / name).read_bytes()
    return _client(httpx.MockTransport(lambda _r: httpx.Response(400, content=content)))


def test_http_400_no_data_acknowledgement_is_no_data() -> None:
    client = _fetch_400("no_data_acknowledgement.xml")
    with pytest.raises(NoDataError) as excinfo:
        client.fetch_raw(PRICE_SERIES, date(2025, 10, 1), date(2025, 10, 2))
    assert TOKEN not in str(excinfo.value)


def test_http_400_other_acknowledgement_is_an_error_with_its_text() -> None:
    client = _fetch_400("too_large_request_acknowledgement.xml")
    with pytest.raises(EntsoeError, match="exceeds the allowed limit") as excinfo:
        client.fetch_raw(PRICE_SERIES, date(2025, 10, 1), date(2025, 10, 2))
    assert not isinstance(excinfo.value, NoDataError)
    assert TOKEN not in str(excinfo.value)


@pytest.mark.parametrize(
    "body", [b"not xml", b"<Other_Document/>", b"<Acknowledgement_MarketDocument/>"]
)
def test_http_400_without_a_usable_acknowledgement_is_an_http_error(body: bytes) -> None:
    client = _client(httpx.MockTransport(lambda _r: httpx.Response(400, content=body)))
    with pytest.raises(EntsoeError, match="HTTP 400"):
        client.fetch_raw(PRICE_SERIES, date(2025, 10, 1), date(2025, 10, 2))


def test_http_200_acknowledgements_are_returned_raw_and_fail_in_the_parser() -> None:
    content = (SYNTHETIC / "too_large_request_acknowledgement.xml").read_bytes()
    client = _client(httpx.MockTransport(lambda _r: httpx.Response(200, content=content)))
    raw = client.fetch_raw(PRICE_SERIES, date(2025, 10, 1), date(2025, 10, 2))
    with pytest.raises(EntsoeError, match="exceeds the allowed limit"):
        parse_document(raw, "q")


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ("<position>2</position>", "<position>two</position>", "not an integer"),
        ("<position>2</position>", "<position>2.5</position>", "not an integer"),
        ("<price.amount>80.0</price.amount>", "<price.amount>abc</price.amount>", "not a number"),
        ("<price.amount>80.0</price.amount>", "<price.amount>NaN</price.amount>", "not finite"),
        ("<price.amount>80.0</price.amount>", "<price.amount>inf</price.amount>", "not finite"),
    ],
)
def test_bad_numbers_are_parse_errors(old: str, new: str, message: str) -> None:
    xml = _doc()
    assert old in xml
    with pytest.raises(ParseError, match=message):
        parse_document(xml.replace(old, new), "q")


def test_period_not_aligned_to_brussels_days_is_warned(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # 22:00Z to 22:00Z in winter is an Athens day, but Brussels midnight is 23:00Z.
    xml = _doc().replace("2025-09-29T22:00Z", "2025-12-31T22:00Z")
    xml = xml.replace("2025-09-30T22:00Z", "2026-01-01T22:00Z")
    with caplog.at_level(logging.WARNING, logger="epp.ingest.entsoe"):
        points = parse_document(xml, "my query")
    assert len(points) == 24
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1
    message = warnings[0].getMessage()
    assert "my query" in message
    assert "2025-12-31T22:00:00+00:00" in message
    assert "2026-01-01T22:00:00+00:00" in message
    assert "Brussels" in message


def test_aligned_period_logs_no_warning(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING, logger="epp.ingest.entsoe"):
        parse_document(_doc(), "q")
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]
