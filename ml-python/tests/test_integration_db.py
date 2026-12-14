"""Integration tests against a disposable Postgres migrated by the pinned dbmate image."""

import re
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any

import httpx
import psycopg
import pytest
from conftest import Database
from helpers import OPENMETEO, SYNTHETIC
from pydantic import SecretStr

from epp.errors import StoreError
from epp.ingest import pipeline
from epp.ingest.checks import DataCheckError
from epp.ingest.entsoe import (
    LOAD_SERIES,
    PRICE_SERIES,
    SOLAR_SERIES,
    WIND_ONSHORE_SERIES,
    EntsoeClient,
)
from epp.ingest.openmeteo import SERIES_IDS, OpenMeteoClient, series_id
from epp.store.observations import read_as_of, write_issued, write_revisable
from epp.timegrid import Point

pytestmark = pytest.mark.integration

Conn = psycopg.Connection[tuple[Any, ...]]

DAY = date(2026, 3, 29)
NEXT_DAY = date(2026, 3, 30)
RETRIEVED = datetime(2026, 3, 28, 15, 0, tzinfo=UTC)
RUNS = [
    datetime(2025, 10, 25, 0, tzinfo=UTC),
    datetime(2025, 10, 25, 12, tzinfo=UTC),
    datetime(2025, 10, 26, 0, tzinfo=UTC),
]
TEMPERATURE = series_id("athens", "temperature_2m")
SHORTWAVE = series_id("athens", "shortwave_radiation")

ENTSOE_FILES = {
    PRICE_SERIES: "price_dst_start_2026-03-29.xml",
    LOAD_SERIES: "load_dst_start_2026-03-29.xml",
    SOLAR_SERIES: "solar_dst_start_2026-03-29.xml",
    WIND_ONSHORE_SERIES: "wind_onshore_dst_start_2026-03-29.xml",
}
ENTSOE_COUNTS = {PRICE_SERIES: 92, LOAD_SERIES: 23, SOLAR_SERIES: 46, WIND_ONSHORE_SERIES: 23}


def _entsoe_client_response(
    request: httpx.Request, price_edit: tuple[str, str] | None = None
) -> httpx.Response:
    params = request.url.params
    if params["documentType"] == "A44":
        name = ENTSOE_FILES[PRICE_SERIES]
    elif params["documentType"] == "A65":
        name = ENTSOE_FILES[LOAD_SERIES]
    else:
        name = ENTSOE_FILES[SOLAR_SERIES if params["psrType"] == "B16" else WIND_ONSHORE_SERIES]
    text = (SYNTHETIC / name).read_text()
    if price_edit is not None and name == ENTSOE_FILES[PRICE_SERIES]:
        assert price_edit[0] in text
        text = text.replace(*price_edit)
    return httpx.Response(200, content=text)


def _entsoe_client(price_edit: tuple[str, str] | None = None) -> EntsoeClient:
    def handler(request: httpx.Request) -> httpx.Response:
        return _entsoe_client_response(request, price_edit)

    return EntsoeClient(
        SecretStr("token"), transport=httpx.MockTransport(handler), sleep=lambda _s: None
    )


def _weather_client() -> OpenMeteoClient:
    def handler(request: httpx.Request) -> httpx.Response:
        run = request.url.params["run"]
        path = OPENMETEO / f"ecmwf_ifs_run_{run.replace(':', '')}Z.json"
        return httpx.Response(200, content=path.read_bytes())

    return OpenMeteoClient(transport=httpx.MockTransport(handler), sleep=lambda _s: None)


def _at(moment: datetime) -> Callable[[], datetime]:
    return lambda: moment


def _count(conn: Conn, series: str | None = None) -> int:
    query = "SELECT count(*) FROM observation"
    if series is None:
        row = conn.execute(query).fetchone()
    else:
        row = conn.execute(query + " WHERE series_id = %s", (series,)).fetchone()
    assert row is not None
    return int(row[0])


def test_migration_seeds_the_series(conn: Conn) -> None:
    rows = conn.execute("SELECT id FROM series").fetchall()
    assert {r[0] for r in rows} == {*ENTSOE_COUNTS, *SERIES_IDS}


def test_table_constraints(conn: Conn) -> None:
    sql = "INSERT INTO observation VALUES (%s, %s, %s, 1, %s, NULL, %s)"
    ts = datetime(2026, 1, 1, tzinfo=UTC)
    with pytest.raises(psycopg.errors.CheckViolation), conn.transaction():
        conn.execute(sql, (PRICE_SERIES, ts, ts, 20, ts))
    with pytest.raises(psycopg.errors.ForeignKeyViolation), conn.transaction():
        conn.execute(sql, ("unknown", ts, ts, 60, ts))


def test_entsoe_flow_counts_and_rerun_is_a_noop(conn: Conn) -> None:
    client = _entsoe_client()
    first = pipeline.ingest_entsoe(conn, client, DAY, NEXT_DAY, _at(RETRIEVED))
    assert first == ENTSOE_COUNTS
    for series, count in ENTSOE_COUNTS.items():
        assert _count(conn, series) == count
    second = pipeline.ingest_entsoe(
        conn, client, DAY, NEXT_DAY, _at(RETRIEVED + timedelta(hours=1))
    )
    assert set(second.values()) == {0}
    assert _count(conn) == sum(ENTSOE_COUNTS.values())


def test_revision_creates_a_second_vintage(conn: Conn) -> None:
    pipeline.ingest_entsoe(conn, _entsoe_client(), DAY, NEXT_DAY, _at(RETRIEVED))
    # Position 5 of the price day starts at 2026-03-29T00:00Z.
    revised_client = _entsoe_client(
        ("<price.amount>56.2</price.amount>", "<price.amount>60.0</price.amount>")
    )
    revised_at = datetime(2026, 3, 28, 18, 0, tzinfo=UTC)
    inserted = pipeline.ingest_entsoe(conn, revised_client, DAY, NEXT_DAY, _at(revised_at))
    assert inserted[PRICE_SERIES] == 1
    assert sum(inserted.values()) == 1
    assert _count(conn, PRICE_SERIES) == 93

    ts = datetime(2026, 3, 29, 0, 0, tzinfo=UTC)
    window = (ts, ts + timedelta(minutes=15))
    rule_time = datetime(2026, 3, 28, 12, 0, tzinfo=UTC)  # D-1 13:00 Brussels (UTC+1)
    assert read_as_of(conn, [PRICE_SERIES], *window, rule_time - timedelta(minutes=1)) == []
    before = read_as_of(conn, [PRICE_SERIES], *window, revised_at - timedelta(minutes=1))
    after = read_as_of(conn, [PRICE_SERIES], *window, revised_at)
    assert [o.value for o in before] == [56.2]
    assert [o.value for o in after] == [60.0]
    assert before[0].available_at == rule_time
    assert after[0].available_at == revised_at
    assert after[0].retrieved_at == revised_at
    assert after[0].issued_at is None


def test_write_revisable_summary_counts(conn: Conn) -> None:
    ts = datetime(2026, 3, 29, 0, tzinfo=UTC)
    points = [Point(ts + timedelta(hours=i), 10.0 + i, 60) for i in range(3)]
    first = write_revisable(conn, LOAD_SERIES, points, RETRIEVED)
    assert (first.new, first.revised, first.unchanged, first.inserted) == (3, 0, 0, 3)
    changed = [points[0], Point(points[1].ts_utc, 99.0, 60), Point(points[2].ts_utc, 12.0, 30)]
    second = write_revisable(conn, LOAD_SERIES, changed, RETRIEVED + timedelta(hours=1))
    assert (second.new, second.revised, second.unchanged, second.inserted) == (0, 2, 1, 2)
    # Same retrieval time and values: the revised rows would collide with themselves.
    third = write_revisable(conn, LOAD_SERIES, changed, RETRIEVED + timedelta(hours=1))
    assert third.inserted == 0
    assert (third.new, third.revised, third.unchanged) == (0, 0, 3)


def test_conflicting_revision_is_skipped_and_warned(
    conn: Conn, caplog: pytest.LogCaptureFixture
) -> None:
    ts = datetime(2026, 3, 29, 0, tzinfo=UTC)
    write_revisable(conn, LOAD_SERIES, [Point(ts, 10.0, 60)], RETRIEVED)
    # Retrieved before the rule time, so the revision would get the existing row's available_at.
    early = datetime(2026, 3, 1, tzinfo=UTC)
    with caplog.at_level("WARNING"):
        summary = write_revisable(conn, LOAD_SERIES, [Point(ts, 99.0, 60)], early)
    assert (summary.revised, summary.skipped_by_conflict, summary.inserted) == (1, 1, 0)
    warnings = [r for r in caplog.records if r.levelname == "WARNING"]
    assert len(warnings) == 1
    assert "not stored" in warnings[0].getMessage()
    assert "later ingest" in warnings[0].getMessage()


def test_weather_flow_counts_and_rerun_is_a_noop(
    conn: Conn, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(pipeline, "run_times", lambda _s, _e: RUNS)
    client = _weather_client()
    now = datetime(2026, 12, 14, tzinfo=UTC)
    first = pipeline.ingest_openmeteo(
        conn, client, date(2025, 10, 25), date(2025, 10, 27), _at(now)
    )
    assert set(first) == set(SERIES_IDS)
    assert first[TEMPERATURE] == 3 * 72
    assert first[SHORTWAVE] == 3 * 71
    assert _count(conn) == sum(first.values())
    second = pipeline.ingest_openmeteo(
        conn, client, date(2025, 10, 25), date(2025, 10, 27), _at(now)
    )
    assert set(second.values()) == {0}
    assert _count(conn) == sum(first.values())


def test_weather_as_of_returns_the_latest_run_known(
    conn: Conn, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(pipeline, "run_times", lambda _s, _e: RUNS)
    now = datetime(2026, 12, 14, tzinfo=UTC)
    pipeline.ingest_openmeteo(
        conn, _weather_client(), date(2025, 10, 25), date(2025, 10, 27), _at(now)
    )
    ts = datetime(2025, 10, 26, 0, tzinfo=UTC)  # in all three runs
    window = (ts, ts + timedelta(hours=1))
    delay = timedelta(hours=7)
    assert read_as_of(conn, [TEMPERATURE], *window, RUNS[0] + delay - timedelta(seconds=1)) == []
    for run, as_of in [
        (RUNS[0], RUNS[0] + delay),
        (RUNS[1], RUNS[1] + delay),
        (RUNS[2], RUNS[2] + delay),
        (RUNS[2], RUNS[2] + delay + timedelta(days=30)),
    ]:
        rows = read_as_of(conn, [TEMPERATURE], *window, as_of)
        assert len(rows) == 1
        assert rows[0].issued_at == run
        assert rows[0].available_at == run + delay
        assert rows[0].resolution_minutes == 60


def test_read_as_of_orders_and_filters(conn: Conn) -> None:
    ts = datetime(2026, 3, 29, 0, tzinfo=UTC)
    points = [Point(ts + timedelta(hours=i), float(i), 60) for i in range(4)]
    write_revisable(conn, LOAD_SERIES, points, RETRIEVED)
    write_revisable(conn, PRICE_SERIES, points, RETRIEVED)
    as_of = datetime(2027, 1, 1, tzinfo=UTC)
    rows = read_as_of(
        conn, [PRICE_SERIES, LOAD_SERIES], ts + timedelta(hours=1), ts + timedelta(hours=3), as_of
    )
    assert [(r.series_id, r.ts_utc.hour) for r in rows] == [
        (PRICE_SERIES, 1),
        (PRICE_SERIES, 2),
        (LOAD_SERIES, 1),
        (LOAD_SERIES, 2),
    ]


def test_write_issued_is_idempotent(conn: Conn) -> None:
    run = RUNS[0]
    points = [Point(run + timedelta(hours=i), float(i), 60) for i in range(5)]
    assert write_issued(conn, TEMPERATURE, points, run, run) == 5
    assert write_issued(conn, TEMPERATURE, points, run, run) == 0


def test_naive_datetimes_are_rejected(conn: Conn) -> None:
    naive = datetime(2026, 1, 1)  # noqa: DTZ001
    with pytest.raises(ValueError, match="timezone-aware"):
        read_as_of(conn, [PRICE_SERIES], naive, naive, naive)


def test_failed_check_leaves_the_table_empty(conn: Conn) -> None:
    client = _entsoe_client(
        ("<price.amount>56.2</price.amount>", "<price.amount>99999.0</price.amount>")
    )
    with pytest.raises(Exception, match="outside the limits"):
        pipeline.ingest_entsoe(conn, client, DAY, NEXT_DAY, _at(RETRIEVED))
    assert _count(conn) == 0


def test_chunks_written_before_a_failed_check_stay_in_the_table(conn: Conn) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        params = request.url.params
        if params["documentType"] == "A69" and params["psrType"] == "B19":
            # Wind ends an hour early and loses its last point: a gap at the end of the day.
            text = (SYNTHETIC / ENTSOE_FILES[WIND_ONSHORE_SERIES]).read_text()
            text = text.replace("2026-03-29T22:00Z", "2026-03-29T21:00Z")
            text = re.sub(r"<Point>\s*<position>23</position>.*?</Point>", "", text, flags=re.S)
            return httpx.Response(200, content=text)
        return _entsoe_client_response(request)

    client = EntsoeClient(
        SecretStr("token"), transport=httpx.MockTransport(handler), sleep=lambda _s: None
    )
    with pytest.raises(DataCheckError, match="gap"):
        pipeline.ingest_entsoe(conn, client, DAY, NEXT_DAY, _at(RETRIEVED))
    # Price, load and solar were written and committed before wind failed.
    assert _count(conn, PRICE_SERIES) == ENTSOE_COUNTS[PRICE_SERIES]
    assert _count(conn, LOAD_SERIES) == ENTSOE_COUNTS[LOAD_SERIES]
    assert _count(conn, SOLAR_SERIES) == ENTSOE_COUNTS[SOLAR_SERIES]
    assert _count(conn, WIND_ONSHORE_SERIES) == 0


def test_down_then_up(database: Database) -> None:
    assert database.dbmate("down") == 0
    with psycopg.connect(database.url) as connection:
        row = connection.execute("SELECT to_regclass('observation')").fetchone()
        assert row is not None
        assert row[0] is None
    assert database.dbmate("up") == 0
    with psycopg.connect(database.url) as connection:
        row = connection.execute("SELECT count(*) FROM series").fetchone()
        assert row is not None
        assert row[0] == len(ENTSOE_COUNTS) + len(SERIES_IDS)


def test_series_missing_from_the_table_is_a_store_error(conn: Conn) -> None:
    points = [Point(datetime(2026, 3, 29, tzinfo=UTC), 1.0, 60)]
    # The availability rule knows PRICE_SERIES, so only the foreign key can fail. The delete is
    # rolled back with the outer transaction.
    with conn.transaction(force_rollback=True):
        conn.execute("DELETE FROM series WHERE id = %s", (PRICE_SERIES,))
        with pytest.raises(StoreError, match=rf"write_revisable.*{PRICE_SERIES}.*ForeignKey"):
            write_revisable(conn, PRICE_SERIES, points, RETRIEVED)
