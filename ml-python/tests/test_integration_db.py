"""Integration tests against a disposable Postgres migrated by the pinned dbmate image."""

import re
import time as clock
from collections.abc import Callable
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import psycopg
import pytest
import responses
from conftest import Database
from fake_chronos import FakePipeline
from fake_tabpfn import FakeRegressor
from helpers import (
    ADMIE,
    OPENMETEO,
    admie_entry,
    admie_listing,
    advancing_clock,
    edited,
    henex_file,
    henex_workbook,
    mock_admie_day,
    mock_admie_files,
    query_params,
)
from history import history, snapshot, store
from requests import PreparedRequest
from test_henex import ARCHIVE_PAGE, _zip

from epp.backtest import walk_forward
from epp.backtest.leaderboard import write_leaderboard
from epp.backtest.run import compute_forecasts, run_backtest
from epp.errors import StoreError
from epp.features import GROUPS, build_features
from epp.ingest import admie, henex, openmeteo, pipeline
from epp.ingest.admie import ATHENS
from epp.ingest.openmeteo import SERIES_IDS, OpenMeteoClient, series_id
from epp.ingest.web import make_session
from epp.models import chronos, ddnn, ddnn_net, tabpfn, trees
from epp.store.observations import Connection as Conn
from epp.store.observations import Snapshot, read_as_of, read_known_at_issue, write_issued
from epp.timegrid import MARKET_TZ, Point, day_bounds, days_between, issue_time

pytestmark = pytest.mark.integration


PRICE = henex.SERIES_ID
LOAD = "admie.load_forecast"
RES = "admie.res_forecast"
ADMIE_SERIES = {s for category in admie.CATEGORIES.values() for s in category.series_ids}
PUBLISHED_SERIES = {*henex.SERIES_IDS, *ADMIE_SERIES}
ISP_RES = "admie.res_forecast_isp"
ISP_LOAD = "admie.load_forecast_isp"
ISP_SERIES = {ISP_RES, ISP_LOAD}
NEW_SERIES = PUBLISHED_SERIES - {PRICE, LOAD, RES}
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
# 09:25 and 13:25 Athens time (UTC+2) on the day before 2026-03-29.
V1 = datetime(2026, 3, 28, 7, 25, tzinfo=UTC)
V2 = datetime(2026, 3, 28, 11, 25, tzinfo=UTC)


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


def _mock_weather() -> None:
    def respond(request: PreparedRequest) -> tuple[int, dict[str, str], bytes]:
        run = query_params(request)["run"]
        path = OPENMETEO / f"ecmwf_ifs_run_{run.replace(':', '')}Z.json"
        return 200, {}, path.read_bytes()

    responses.add_callback(responses.GET, openmeteo.BASE_URL, callback=respond)


def _mock_henex_archive(name: str, raw: bytes, year: str) -> None:
    archive = _zip({f"Results/DAM/{name}": raw})
    responses.get(henex.ARCHIVE_PAGE, body=ARCHIVE_PAGE.replace("2024_", f"{year}_"))
    responses.get(f"{henex.BASE_URL}/el/c/document_library/get_file", body=archive)


def test_migration_seeds_the_series(conn: Conn) -> None:
    rows = conn.execute("SELECT id FROM series").fetchall()
    assert {r[0] for r in rows} == {*PUBLISHED_SERIES, *SERIES_IDS}


@responses.activate
@pytest.mark.usefixtures("forecasts_only")
def test_admie_flow_counts_and_rerun_is_a_noop(conn: Conn) -> None:
    mock_admie_day(responses.mock, "20260329")
    first = pipeline.ingest_admie(conn, make_session(), DAY, NEXT_DAY, now=_at(RETRIEVED))
    assert first == {LOAD: 2 * 92, RES: 2 * 92}
    second = pipeline.ingest_admie(conn, make_session(), DAY, NEXT_DAY, now=_at(RETRIEVED))
    assert set(second.values()) == {0}
    assert _count(conn) == 4 * 92


@responses.activate
@pytest.mark.usefixtures("forecasts_only")
def test_admie_file_published_in_the_same_minute_as_a_stored_one_is_fetched(conn: Conn) -> None:
    mock_admie_day(responses.mock, "20260329")
    # Another delivery day, published in the same minute as version 1 of DAY.
    other_day = [Point(datetime(2026, 3, 28, 11, tzinfo=UTC), 1.0, 15)]
    write_issued(conn, LOAD, other_day, V1, RETRIEVED)
    inserted = pipeline.ingest_admie(conn, make_session(), DAY, NEXT_DAY, now=_at(RETRIEVED))
    assert inserted == {LOAD: 2 * 92, RES: 2 * 92}


@responses.activate
@pytest.mark.usefixtures("forecasts_only")
def test_admie_as_of_returns_the_version_known_at_the_time(conn: Conn) -> None:
    mock_admie_day(responses.mock, "20260329")
    pipeline.ingest_admie(conn, make_session(), DAY, NEXT_DAY, now=_at(RETRIEVED))
    ts = datetime(2026, 3, 29, 1, 0, tzinfo=UTC)
    window = (ts, ts + timedelta(minutes=15))
    assert read_as_of(snapshot(conn), [LOAD], *window, V1 - timedelta(seconds=1)) == []
    first = read_as_of(snapshot(conn), [LOAD], *window, V1)
    second = read_as_of(snapshot(conn), [LOAD], *window, V2)
    assert [(o.issued_at, o.available_at, o.resolution_minutes) for o in first] == [(V1, V1, 15)]
    assert [(o.issued_at, o.available_at) for o in second] == [(V2, V2)]
    assert first[0].retrieved_at == RETRIEVED


@responses.activate
@pytest.mark.usefixtures("forecasts_only")
def test_files_written_before_a_failed_one_stay_in_the_table(conn: Conn) -> None:
    mock_admie_day(responses.mock, "20260329")
    listing = admie_listing("ISP1DayAheadLoadForecast", "20260329")
    url = next(item["file_path"] for item in listing if item["file_path"].endswith("_01.xlsx"))
    wrong_day = (ADMIE / "20251001_ISP1DayAheadLoadForecast_01.xlsx").read_bytes()
    responses.replace(responses.GET, url, body=wrong_day)
    with pytest.raises(pipeline.MissingDataError, match=r"admie.load_forecast: 1 bad files"):
        pipeline.ingest_admie(conn, make_session(), DAY, NEXT_DAY, now=_at(RETRIEVED))
    # The bad file is skipped: version 2 of the load and both versions of the RES are written.
    assert _count(conn, LOAD) == 92
    assert _count(conn, RES) == 184


@responses.activate
def test_henex_flow_counts_and_availability(conn: Conn, tmp_path: Path) -> None:
    _mock_henex_archive("20241027_EL-DAM_Results_EN_v01.xlsx", henex_file("20241027"), "2024")
    day, end = date(2024, 10, 27), date(2024, 10, 28)
    first = pipeline.ingest_henex(conn, make_session(), day, end, tmp_path, now=_at(RETRIEVED))
    assert first == dict.fromkeys(henex.SERIES_IDS, 25)
    second = pipeline.ingest_henex(conn, make_session(), day, end, tmp_path, now=_at(RETRIEVED))
    assert second == dict.fromkeys(henex.SERIES_IDS, 0)
    published = datetime(2024, 10, 26, 12, 21, 7, tzinfo=UTC)  # 14:21:07 CEST
    start = datetime(2024, 10, 26, 22, tzinfo=UTC)
    stop = start + timedelta(days=1, hours=1)
    rows = read_as_of(snapshot(conn), [PRICE], start, stop, published)
    assert len(rows) == 25
    assert {(r.issued_at, r.available_at) for r in rows} == {(published, published)}
    volumes = read_as_of(snapshot(conn), list(henex.SERIES_IDS), start, stop, published)
    assert len(volumes) == 25 * len(henex.SERIES_IDS)
    assert read_as_of(snapshot(conn), [PRICE], start, stop, published - timedelta(seconds=1)) == []


@responses.activate
def test_weather_flow_counts_and_rerun_is_a_noop(
    conn: Conn, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(pipeline, "run_times", lambda _s, _e: RUNS)
    _mock_weather()
    client = OpenMeteoClient(make_session())
    now = datetime(2026, 12, 14, tzinfo=UTC)
    args = (date(2025, 10, 25), date(2025, 10, 27), _at(now))
    first = pipeline.ingest_openmeteo(conn, client, *args)
    assert set(first) == set(SERIES_IDS)
    assert first[TEMPERATURE] == 3 * 72
    assert first[SHORTWAVE] == 3 * 71
    assert _count(conn) == sum(first.values())
    downloads = len(responses.calls)
    assert pipeline.ingest_openmeteo(conn, client, *args) == {}
    assert len(responses.calls) == downloads
    assert _count(conn) == sum(first.values())


@responses.activate
def test_weather_run_missing_a_series_is_fetched_again(
    conn: Conn, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(pipeline, "run_times", lambda _s, _e: RUNS)
    _mock_weather()
    client = OpenMeteoClient(make_session())
    args = (date(2025, 10, 25), date(2025, 10, 27), _at(datetime(2026, 12, 14, tzinfo=UTC)))
    pipeline.ingest_openmeteo(conn, client, *args)
    conn.execute(
        "DELETE FROM observation WHERE series_id = %s AND issued_at = %s", (TEMPERATURE, RUNS[1])
    )
    downloads = len(responses.calls)
    again = pipeline.ingest_openmeteo(conn, client, *args)
    assert len(responses.calls) - downloads == 1
    assert again[TEMPERATURE] == 72
    assert sum(again.values()) == 72


@responses.activate
def test_weather_as_of_returns_the_latest_run_known(
    conn: Conn, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(pipeline, "run_times", lambda _s, _e: RUNS)
    _mock_weather()
    now = datetime(2026, 12, 14, tzinfo=UTC)
    pipeline.ingest_openmeteo(
        conn, OpenMeteoClient(make_session()), date(2025, 10, 25), date(2025, 10, 27), _at(now)
    )
    ts = datetime(2025, 10, 26, 0, tzinfo=UTC)  # in all three runs
    window = (ts, ts + timedelta(hours=1))
    delay = timedelta(hours=7)
    assert (
        read_as_of(snapshot(conn), [TEMPERATURE], *window, RUNS[0] + delay - timedelta(seconds=1))
        == []
    )
    for run, as_of in [
        (RUNS[0], RUNS[0] + delay),
        (RUNS[1], RUNS[1] + delay),
        (RUNS[2], RUNS[2] + delay),
        (RUNS[2], RUNS[2] + delay + timedelta(days=30)),
    ]:
        rows = read_as_of(snapshot(conn), [TEMPERATURE], *window, as_of)
        assert len(rows) == 1
        assert rows[0].issued_at == run
        assert rows[0].available_at == run + delay
        assert rows[0].resolution_minutes == 60


def test_read_as_of_orders_by_series_then_time(conn: Conn) -> None:
    ts = datetime(2026, 3, 29, 0, tzinfo=UTC)
    points = [Point(ts + timedelta(hours=i), float(i), 60) for i in range(4)]
    write_issued(conn, LOAD, points, V1, RETRIEVED)
    write_issued(conn, PRICE, points, V1, RETRIEVED)
    as_of = datetime(2027, 1, 1, tzinfo=UTC)
    rows = read_as_of(
        snapshot(conn), [PRICE, LOAD], ts + timedelta(hours=1), ts + timedelta(hours=3), as_of
    )
    assert [(r.series_id, r.ts_utc.hour) for r in rows] == [
        (LOAD, 1),
        (LOAD, 2),
        (PRICE, 1),
        (PRICE, 2),
    ]


def test_a_snapshot_hides_the_vintages_retrieved_after_its_cutoff(conn: Conn) -> None:
    earlier, later = V1 - timedelta(hours=1), V1
    first_retrieved = RETRIEVED
    second_retrieved = RETRIEVED + timedelta(days=1)
    ts = day_bounds(DAY, MARKET_TZ)[0]
    write_issued(conn, LOAD, [Point(ts, 1.0, 60)], earlier, first_retrieved)
    write_issued(conn, LOAD, [Point(ts, 2.0, 60)], later, second_retrieved)
    window = (ts, ts + timedelta(hours=1))
    far = datetime(2100, 1, 1, tzinfo=UTC)
    for cutoff, expected in (
        (first_retrieved - timedelta(seconds=1), []),
        (first_retrieved, [1.0]),
        (second_retrieved - timedelta(seconds=1), [1.0]),
        (second_retrieved, [2.0]),
        (far, [2.0]),
    ):
        snapshot = Snapshot(conn, cutoff)
        assert [o.value for o in read_as_of(snapshot, [LOAD], *window, far)] == expected
        known = read_known_at_issue(snapshot, [LOAD], [DAY])
        assert known["value"].tolist() == expected
    with pytest.raises(ValueError, match="cutoff must be timezone-aware"):
        Snapshot(conn, datetime(2026, 3, 28, 15))  # noqa: DTZ001


def test_write_issued_is_idempotent(conn: Conn) -> None:
    run = RUNS[0]
    points = [Point(run + timedelta(hours=i), float(i), 60) for i in range(5)]
    assert write_issued(conn, TEMPERATURE, points, run, run) == 5
    assert write_issued(conn, TEMPERATURE, points, run, run) == 0


def test_a_later_version_of_the_same_values_is_a_new_vintage(conn: Conn) -> None:
    points = [Point(datetime(2026, 3, 29, tzinfo=UTC), 1.0, 60)]
    assert write_issued(conn, LOAD, points, V1, RETRIEVED) == 1
    assert write_issued(conn, LOAD, points, V2, RETRIEVED) == 1


def test_naive_datetimes_are_rejected(conn: Conn) -> None:
    naive = datetime(2026, 1, 1)  # noqa: DTZ001
    with pytest.raises(ValueError, match="timezone-aware"):
        read_as_of(snapshot(conn), [PRICE], naive, naive, naive)


@responses.activate
def test_failed_check_leaves_the_table_empty(conn: Conn, tmp_path: Path) -> None:
    raw = henex_workbook([("LOAD", hour, 99999.0) for hour in range(24)])
    _mock_henex_archive("20250930_EL-DAM_Results_EN_v01.xlsx", raw, "2025")
    now = _at(datetime(2025, 10, 1, 12, tzinfo=UTC))
    with pytest.raises(pipeline.MissingDataError, match="1 bad files"):
        pipeline.ingest_henex(
            conn, make_session(), date(2025, 9, 30), date(2025, 10, 1), tmp_path, now=now
        )
    assert _count(conn) == 0


def test_migration_of_the_backtest_runs_down_then_up(database: Database) -> None:
    tables = ("backtest_run", "backtest_score", "backtest_model")
    with psycopg.connect(database.url, autocommit=True) as connection:
        run = connection.execute(
            "INSERT INTO backtest_run (git_sha, git_dirty, lock_sha256, data_cutoff, data_sha256, "
            "window_start, window_end, duration_seconds, peak_memory_mb, folder) "
            "VALUES ('a', false, 'b', %s, 'c', %s, %s, 1, 1, 'folder') RETURNING id",
            (V1, DAY, NEXT_DAY),
        ).fetchone()
        assert run is not None
        connection.execute(
            "INSERT INTO backtest_score (run_id, model, scope, days, mae, rmse, rmae) "
            "VALUES (%s, 'm', 'all', 1, 1, 1, 1)",
            (run[0],),
        )
        connection.execute(
            "INSERT INTO backtest_model (run_id, model, config) VALUES (%s, 'm', '{}')", (run[0],)
        )
    # The unit series, the jobs role, the forecasts, then these tables.
    assert database.dbmate("down") == 0
    assert database.dbmate("down") == 0
    assert database.dbmate("down") == 0
    assert database.dbmate("down") == 0
    with psycopg.connect(database.url) as connection:
        for table in tables:
            row = connection.execute("SELECT to_regclass(%s)", (table,)).fetchone()
            assert row is not None
            assert row[0] is None
        row = connection.execute("SELECT count(*) FROM series").fetchone()
        assert row is not None
        assert row[0] == len(PUBLISHED_SERIES - set(admie.UNIT_SERIES)) + len(SERIES_IDS)
    assert database.dbmate("up") == 0
    with psycopg.connect(database.url) as connection:
        for table in tables:
            row = connection.execute(f"SELECT count(*) FROM {table}").fetchone()  # noqa: S608
            assert row is not None
            assert row[0] == 0


def test_migration_of_the_new_series_down_then_up(database: Database) -> None:
    with psycopg.connect(database.url, autocommit=True) as connection:
        connection.execute("TRUNCATE observation")
        daily = datetime(2026, 3, 28, 23, tzinfo=UTC)
        for series in (LOAD, "admie.available_gas", "henex.volume.load"):
            resolution = 15 if series == LOAD else 1380
            connection.execute(
                "INSERT INTO observation VALUES (%s, %s, %s, 1, %s, %s, %s)",
                (series, daily, V1, resolution, V1, RETRIEVED),
            )
    # The unit series, the jobs role, the forecasts, the backtest runs, the ISP forecasts, then
    # these series.
    assert database.dbmate("down") == 0
    assert database.dbmate("down") == 0
    assert database.dbmate("down") == 0
    assert database.dbmate("down") == 0
    assert database.dbmate("down") == 0
    assert database.dbmate("down") == 0
    with psycopg.connect(database.url) as connection:
        rows = connection.execute("SELECT series_id FROM observation").fetchall()
        assert [r[0] for r in rows] == [LOAD]
        ids = {r[0] for r in connection.execute("SELECT id FROM series").fetchall()}
        assert ids == {PRICE, LOAD, RES, *SERIES_IDS}
        with pytest.raises(psycopg.errors.CheckViolation):
            connection.execute(
                "INSERT INTO observation VALUES (%s, %s, %s, 1, 1440, %s, %s)",
                (LOAD, daily, V1, V1, RETRIEVED),
            )
    assert database.dbmate("up") == 0
    with psycopg.connect(database.url) as connection:
        row = connection.execute("SELECT count(*) FROM series").fetchone()
        assert row is not None
        assert row[0] == len(PUBLISHED_SERIES) + len(SERIES_IDS)
        for minutes in (1380, 1440, 1500):
            with connection.transaction(force_rollback=True):
                connection.execute(
                    "INSERT INTO observation VALUES (%s, %s, %s, 1, %s, %s, %s)",
                    ("admie.available_gas", daily, V1, minutes, V1, RETRIEVED),
                )


def test_migration_of_the_isp_forecasts_down_then_up(database: Database) -> None:
    with psycopg.connect(database.url, autocommit=True) as connection:
        connection.execute("TRUNCATE observation")
        for series in (LOAD, ISP_RES):
            connection.execute(
                "INSERT INTO observation VALUES (%s, %s, %s, 1, 15, %s, %s)",
                (series, V1, V1, V1, RETRIEVED),
            )
    # The unit series, the jobs role, the forecasts, the backtest runs, then the ISP forecasts.
    assert database.dbmate("down") == 0
    assert database.dbmate("down") == 0
    assert database.dbmate("down") == 0
    assert database.dbmate("down") == 0
    assert database.dbmate("down") == 0
    with psycopg.connect(database.url) as connection:
        rows = connection.execute("SELECT series_id FROM observation").fetchall()
        assert [r[0] for r in rows] == [LOAD]
        ids = {r[0] for r in connection.execute("SELECT id FROM series").fetchall()}
        assert ids == PUBLISHED_SERIES - ISP_SERIES - set(admie.UNIT_SERIES) | {*SERIES_IDS}
    assert database.dbmate("up") == 0
    with psycopg.connect(database.url) as connection:
        ids = {r[0] for r in connection.execute("SELECT id FROM series").fetchall()}
        assert ids == {*PUBLISHED_SERIES, *SERIES_IDS}


def test_all_migrations_down_then_up(database: Database) -> None:
    for _ in range(7):
        assert database.dbmate("down") == 0
    with psycopg.connect(database.url) as connection:
        row = connection.execute("SELECT to_regclass('observation')").fetchone()
        assert row is not None
        assert row[0] is None
    assert database.dbmate("up") == 0
    with psycopg.connect(database.url) as connection:
        row = connection.execute("SELECT count(*) FROM series").fetchone()
        assert row is not None
        assert row[0] == len(PUBLISHED_SERIES) + len(SERIES_IDS)


def _gate_entry(category: str, day: date) -> dict[str, str]:
    """A version published at 09:35 Athens time on the day before ``day``."""
    return admie_entry(category, day, 1, f"{day - timedelta(days=1):%d.%m.%Y} 09:35")


@responses.activate
@pytest.mark.parametrize(
    ("day", "count", "step", "daily_minutes", "published"),
    [
        # A 23 hour day and a 25 hour day. Version 1 is out at 09:35 Athens time on the day before.
        (date(2025, 3, 30), 46, 30, 1380, datetime(2025, 3, 29, 7, 35, tzinfo=UTC)),
        (date(2025, 10, 26), 100, 15, 1500, datetime(2025, 10, 25, 6, 35, tzinfo=UTC)),
    ],
)
def test_requirements_and_availability_are_stored_and_read_back(  # noqa: PLR0913, PLR0917
    conn: Conn,
    monkeypatch: pytest.MonkeyPatch,
    day: date,
    count: int,
    step: int,
    daily_minutes: int,
    published: datetime,
) -> None:
    requirements_name, availability_name = "ISP1Requirements", "ISP1UnitAvailabilities"
    requirements = (ADMIE / f"{day:%Y%m%d}_ISP1Requirements_01.xlsx").read_bytes()
    # The recorded availability file is of another day, so its header gets the day of the test.
    recorded = (ADMIE / "20261209_ISP1UnitAvailabilities_01.xlsx").read_bytes()
    availability = edited(recorded, {(2, 3): f"for {day:%d/%m/%Y}"})
    chosen = (requirements_name, availability_name)
    monkeypatch.setattr(admie, "CATEGORIES", {n: admie.CATEGORIES[n] for n in chosen})
    for category, raw in ((requirements_name, requirements), (availability_name, availability)):
        entry = admie_entry(category, day, 1, f"{published.astimezone(ATHENS):%d.%m.%Y %H:%M}")
        mock_admie_files(responses.mock, category, [entry], raw)
    end = day + timedelta(days=1)
    first = pipeline.ingest_admie(conn, make_session(), day, end, now=_at(RETRIEVED))
    requirement_series = admie.CATEGORIES[requirements_name].series_ids
    availability_series = admie.CATEGORIES[availability_name].series_ids
    # The availability file lists 38 of the units, the others get no row.
    assert {s: first[s] for s in requirement_series} == dict.fromkeys(requirement_series, count)
    assert {first[s] for s in availability_series[:3]} == {1}
    assert sum(first[s] for s in admie.UNIT_SERIES) == 38
    downloads = len(responses.calls)
    second = pipeline.ingest_admie(conn, make_session(), day, end, now=_at(RETRIEVED))
    assert set(second.values()) == {0}
    assert len(responses.calls) - downloads == 2  # one listing per category, no file
    start = datetime.combine(day, time(), tzinfo=MARKET_TZ).astimezone(UTC)
    stop = datetime.combine(end, time(), tzinfo=MARKET_TZ).astimezone(UTC)
    as_of = datetime(2027, 1, 1, tzinfo=UTC)
    daily = read_as_of(
        snapshot(conn), ["admie.available_lignite", "admie.available_gas"], start, stop, as_of
    )
    assert [(o.series_id, o.ts_utc, o.resolution_minutes) for o in daily] == [
        ("admie.available_gas", start, daily_minutes),
        ("admie.available_lignite", start, daily_minutes),
    ]
    assert [(o.value, o.issued_at, o.available_at) for o in daily] == [
        (5089.0, published, published),
        (595.0, published, published),
    ]
    reserve = read_as_of(snapshot(conn), ["admie.reserve_up"], start, stop, as_of)
    assert len(reserve) == count
    assert {o.resolution_minutes for o in reserve} == {step}
    assert (
        read_as_of(
            snapshot(conn), ["admie.reserve_up"], start, stop, published - timedelta(seconds=1)
        )
        == []
    )


@responses.activate
def test_a_loaded_requirements_file_gets_only_the_two_new_series_on_a_rerun(
    conn: Conn, monkeypatch: pytest.MonkeyPatch
) -> None:
    day = date(2025, 10, 1)
    name = "ISP1Requirements"
    raw = (ADMIE / f"{day:%Y%m%d}_ISP1Requirements_01.xlsx").read_bytes()
    monkeypatch.setattr(admie, "CATEGORIES", {name: admie.CATEGORIES[name]})
    mock_admie_files(responses.mock, name, [_gate_entry(name, day)], raw)
    published = datetime(2025, 9, 30, 6, 35, tzinfo=UTC)
    # A database from before the two series: the four old ones of the file are stored.
    item = admie.ListedFile("https://example.invalid/x", day, published)
    for stored, vintage in admie.parse_requirements(raw, item).items():
        if stored not in ISP_SERIES:
            write_issued(conn, stored, vintage.points, published, RETRIEVED)
    end = day + timedelta(days=1)
    inserted = pipeline.ingest_admie(conn, make_session(), day, end, now=_at(RETRIEVED))
    old = set(admie.CATEGORIES[name].series_ids) - ISP_SERIES
    assert inserted == {**dict.fromkeys(ISP_SERIES, 96), **dict.fromkeys(old, 0)}
    assert _count(conn) == 6 * 96
    downloads = len(responses.calls)
    again = pipeline.ingest_admie(conn, make_session(), day, end, now=_at(RETRIEVED))
    assert set(again.values()) == {0}
    assert len(responses.calls) - downloads == 1  # the listing, no file


@responses.activate
def test_a_rerun_adds_the_units_to_a_stored_availability_file(
    conn: Conn, monkeypatch: pytest.MonkeyPatch
) -> None:
    day, end = date(2026, 12, 9), date(2026, 12, 10)
    name = "ISP1UnitAvailabilities"
    raw = (ADMIE / f"{day:%Y%m%d}_{name}_01.xlsx").read_bytes()
    monkeypatch.setattr(admie, "CATEGORIES", {name: admie.CATEGORIES[name]})
    mock_admie_files(responses.mock, name, [_gate_entry(name, day)], raw)
    published = datetime(2026, 12, 8, 7, 35, tzinfo=UTC)
    # A database from before the unit series: the three fuels of the file are stored.
    item = admie.ListedFile("https://example.invalid/x", day, published)
    vintages = admie.parse_availability(raw, item)
    fuels = admie.CATEGORIES[name].series_ids[:3]
    for series in fuels:
        write_issued(conn, series, vintages[series].points, published, RETRIEVED)
    query = "SELECT * FROM observation WHERE series_id = ANY(%s) ORDER BY series_id"
    stored = conn.execute(query, (list(fuels),)).fetchall()
    features = build_features(snapshot(conn), [day], list(GROUPS))

    later = RETRIEVED + timedelta(days=1)
    inserted = pipeline.ingest_admie(conn, make_session(), day, end, now=_at(later))
    assert {inserted[s] for s in fuels} == {0}
    assert sum(inserted.values()) == 38
    assert conn.execute(query, (list(fuels),)).fetchall() == stored
    # The features do not change with the unit rows.
    pd.testing.assert_frame_equal(build_features(snapshot(conn), [day], list(GROUPS)), features)
    units = conn.execute(
        "SELECT series_id, value FROM observation WHERE series_id = ANY(%s)",
        (list(admie.UNIT_SERIES),),
    ).fetchall()
    sums = dict.fromkeys(fuels, 0.0)
    fuel_of = {admie.unit_series_id(unit): fuel for unit, fuel in admie.FUEL_BY_UNIT.items()}
    for series, value in units:
        sums[fuel_of[series]] += value
    assert sums == {row[0]: pytest.approx(row[3]) for row in stored}

    downloads = len(responses.calls)
    again = pipeline.ingest_admie(conn, make_session(), day, end, now=_at(later))
    assert set(again.values()) == {0}
    assert len(responses.calls) - downloads == 1  # the listing, no file


def test_migration_of_the_unit_series_down_then_up(database: Database) -> None:
    with psycopg.connect(database.url, autocommit=True) as connection:
        connection.execute("TRUNCATE observation")
        for series in ("admie.available_gas", "admie.available_unit.lavrio4"):
            connection.execute(
                "INSERT INTO observation VALUES (%s, %s, %s, 1, 1440, %s, %s)",
                (series, V1, V1, V1, RETRIEVED),
            )
    # The unit series.
    assert database.dbmate("down") == 0
    with psycopg.connect(database.url) as connection:
        rows = connection.execute("SELECT series_id FROM observation").fetchall()
        assert [r[0] for r in rows] == ["admie.available_gas"]
        ids = {r[0] for r in connection.execute("SELECT id FROM series").fetchall()}
        assert ids == PUBLISHED_SERIES - set(admie.UNIT_SERIES) | {*SERIES_IDS}
    assert database.dbmate("up") == 0
    with psycopg.connect(database.url) as connection:
        ids = {r[0] for r in connection.execute("SELECT id FROM series").fetchall()}
        assert ids == {*PUBLISHED_SERIES, *SERIES_IDS}


def test_series_missing_from_the_table_is_a_store_error(conn: Conn) -> None:
    points = [Point(datetime(2026, 3, 29, tzinfo=UTC), 1.0, 60)]
    # The availability rule knows the price series, so only the foreign key can fail. The delete
    # is rolled back with the outer transaction.
    with conn.transaction(force_rollback=True):
        conn.execute("DELETE FROM series WHERE id = %s", (PRICE,))
        with pytest.raises(StoreError, match=rf"write_issued.*{PRICE}.*ForeignKey"):
            write_issued(conn, PRICE, points, V1, RETRIEVED)


def test_run_backtest_writes_the_report_over_the_change_to_15_minutes(
    conn: Conn, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rng = np.random.default_rng(1)
    first, start, end = date(2025, 7, 14), date(2025, 9, 15), date(2025, 11, 24)
    for day in days_between(first, end):
        begin, finish = day_bounds(day, MARKET_TZ)
        # Hourly before 2025-10-01 and every 15 minutes from then on, out at 14:20 on D-1.
        minutes = 60 if day < date(2025, 10, 1) else 15
        count = int((finish - begin) / timedelta(minutes=minutes))
        points = [
            Point(begin + timedelta(minutes=minutes * i), float(rng.normal(100, 20)), minutes)
            for i in range(count)
        ]
        published = issue_time(day) + timedelta(hours=4, minutes=20)
        write_issued(conn, PRICE, points, published, published)

    report = run_backtest(conn, start, end, tmp_path)

    assert report.name == "report.md"
    assert re.fullmatch(r"2025-09-15_2025-11-24_\d{8}T\d{6}Z", report.parent.name)
    assert report.parent.parent == tmp_path
    text = report.read_text(encoding="utf-8")
    assert "70 days, 70 scored and 0 excluded" in text
    for heading in ("## Scores", "## MAE per hour", "## Diebold-Mariano tests"):
        assert heading in text
    assert "| before 2025-10-01 | epf_naive |" in text
    assert "| from 2025-10-01 | epf_naive |" in text
    assert "| yesterday vs epf_naive |" in text
    assert "## Prediction intervals" in text
    assert "## Penalties" not in text
    # 69 days of 96 quarter-hours and 2025-10-26 with 100, plus the header.
    csv = report.with_name("forecasts.csv").read_text(encoding="utf-8").splitlines()
    assert len(csv) == 69 * 96 + 100 + 1
    # A rerun is a new folder: the earlier result stays.
    advancing_clock(monkeypatch)
    again = run_backtest(conn, start, end, tmp_path)
    assert again.parent != report.parent
    assert report.is_file()
    assert again.is_file()


def test_run_backtest_of_two_ridge_models_on_generated_data(conn: Conn, tmp_path: Path) -> None:
    start, end = date(2025, 9, 15), date(2025, 10, 13)
    store(conn, history(start - timedelta(days=170), end))
    began = clock.monotonic()
    report = run_backtest(conn, start, end, tmp_path, ["ridge", "ridge_full"])
    assert clock.monotonic() - began < 60
    text = report.read_text(encoding="utf-8")
    for heading in ("## Prediction intervals", "## Fallback days", "## Penalties"):
        assert heading in text
    assert "28 days, 28 scored and 0 excluded" in text
    for pair in ("ridge vs epf_naive", "ridge_full vs epf_naive", "ridge_full vs ridge"):
        assert f"| {pair} |" in text
    assert "yesterday vs last_week" not in text
    frame = pd.read_csv(report.with_name("forecasts.csv"))
    models = ["yesterday", "last_week", "epf_naive", "ridge", "ridge_full"]
    bands = [f"{m}_{q}" for m in models for q in ("p10", "p90")]
    assert list(frame.columns) == ["ts_utc", "day", *models, *bands]
    assert frame[[*models, *bands]].notna().all().all()


def test_run_backtest_of_both_tree_libraries_on_generated_data(
    conn: Conn, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The search is the same with fewer trees, and quicker.
    monkeypatch.setattr(trees, "MAX_TREES", 60)
    start, end = date(2025, 9, 15), date(2025, 9, 29)
    store(conn, history(start - timedelta(days=170), end))
    report = run_backtest(conn, start, end, tmp_path, ["ridge", "xgboost", "lightgbm"])
    text = report.read_text(encoding="utf-8")
    assert "14 days, 14 scored and 0 excluded" in text
    assert "## Trees" in text
    section = text.split("## Trees")[1].split("\n## ")[0]
    rows = [line for line in section.splitlines() if line.startswith("| ")]
    assert [row.split(" | ")[0] for row in rows[1:]] == ["| xgboost", "| lightgbm"]
    for pair in ("xgboost vs epf_naive", "lightgbm vs ridge", "xgboost vs ridge"):
        assert f"| {pair} |" in text
    assert "vs lear |" not in text
    frame = pd.read_csv(report.with_name("forecasts.csv"))
    assert frame[["xgboost", "xgboost_p10", "lightgbm_p90"]].notna().all().all()
    stored = conn.execute(
        "SELECT config FROM backtest_model WHERE model = 'lightgbm' ORDER BY run_id DESC LIMIT 1"
    ).fetchone()
    assert stored is not None
    assert stored[0]["kind"] == "trees"
    assert stored[0]["settings"]["max_trees"] == 60


def test_run_backtest_of_chronos_with_a_fake_pipeline_on_generated_data(
    conn: Conn, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(chronos, "load_pipeline", FakePipeline)
    start, end = date(2025, 11, 10), date(2025, 11, 24)
    store(conn, history(start - timedelta(days=150), end))
    report = run_backtest(conn, start, end, tmp_path, ["chronos"])
    text = report.read_text(encoding="utf-8")
    assert "14 days, 14 scored and 0 excluded" in text
    assert "## Pretrained models" in text
    assert "amazon/chronos-2 at commit 95a9710e2596287d08352589f42634fa5abdf0a7" in text
    assert "chronos has its own band" in text
    assert "| chronos vs epf_naive |" in text
    assert "| from 2025-11-01 | chronos |" in text
    assert "## Training days" not in text
    frame = pd.read_csv(report.with_name("forecasts.csv"))
    assert frame[["chronos", "chronos_p10", "chronos_p90"]].notna().all().all()
    assert (frame["chronos_p10"] < frame["chronos"]).all()
    assert (frame["chronos"] < frame["chronos_p90"]).all()
    stored = conn.execute(
        "SELECT config FROM backtest_model WHERE model = 'chronos' ORDER BY run_id DESC LIMIT 1"
    ).fetchone()
    assert stored is not None
    assert stored[0]["kind"] == "chronos"
    assert stored[0]["settings"]["revision"] == "95a9710e2596287d08352589f42634fa5abdf0a7"
    assert stored[0]["settings"]["context_length"] == 8064
    assert stored[0]["settings"]["device"] == "cpu"


def test_run_backtest_of_tabpfn_with_a_fake_regressor_on_generated_data(
    conn: Conn, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tabpfn, "load_regressor", FakeRegressor)
    start, end = date(2025, 11, 10), date(2025, 11, 24)
    store(conn, history(start - timedelta(days=170), end))
    report = run_backtest(conn, start, end, tmp_path, ["tabpfn"])
    text = report.read_text(encoding="utf-8")
    assert "14 days, 14 scored and 0 excluded" in text
    assert "## Pretrained models" in text
    assert "Prior-Labs/TabPFN-v2-reg (TabPFN version 2) at commit " + tabpfn.REVISION in text
    assert "tabpfn has its own band" in text
    assert "| tabpfn vs epf_naive |" in text
    assert "| from 2025-11-01 | tabpfn |" in text
    assert "| tabpfn | " in text.split("## Training days")[1]
    frame = pd.read_csv(report.with_name("forecasts.csv"))
    assert frame[["tabpfn", "tabpfn_p10", "tabpfn_p90"]].notna().all().all()
    assert (frame["tabpfn_p10"] < frame["tabpfn"]).all()
    assert (frame["tabpfn"] < frame["tabpfn_p90"]).all()
    stored = conn.execute(
        "SELECT config FROM backtest_model WHERE model = 'tabpfn' ORDER BY run_id DESC LIMIT 1"
    ).fetchone()
    assert stored is not None
    assert stored[0]["kind"] == "tabpfn"
    assert stored[0]["settings"]["revision"] == tabpfn.REVISION
    assert stored[0]["settings"]["context_days"] == 365
    assert stored[0]["settings"]["device"] == "cpu"


def test_run_backtest_of_an_average_scores_its_members_too(
    conn: Conn, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(chronos, "load_pipeline", FakePipeline)
    monkeypatch.setattr(tabpfn, "load_regressor", FakeRegressor)
    start, end = date(2025, 11, 10), date(2025, 11, 24)
    store(conn, history(start - timedelta(days=170), end))
    result = compute_forecasts(snapshot(conn), start, end, ["average"])
    assert list(result.runs) == ["chronos", "tabpfn", "average"]
    table = result.table
    expected = (table["chronos"] + table["tabpfn"]) / 2
    pd.testing.assert_series_equal(table["average"], expected, check_names=False)
    expected_low = (table["chronos_p10"] + table["tabpfn_p10"]) / 2
    pd.testing.assert_series_equal(table["average_p10"], expected_low, check_names=False)
    report = run_backtest(conn, start, end, tmp_path, ["average"])
    text = report.read_text(encoding="utf-8")
    assert "14 days, 14 scored and 0 excluded" in text
    assert "## Averages" in text
    assert "average is the mean of chronos and tabpfn, with equal weights" in text
    for pair in ("average vs chronos", "average vs tabpfn", "average vs epf_naive"):
        assert f"| {pair} |" in text
    assert "chronos, tabpfn, average have its own band" in text
    frame = pd.read_csv(report.with_name("forecasts.csv"))
    assert frame[["average", "average_p10", "average_p90"]].notna().all().all()
    stored = conn.execute(
        "SELECT config FROM backtest_model WHERE model = 'average' ORDER BY run_id DESC LIMIT 1"
    ).fetchone()
    assert stored is not None
    assert stored[0] == {"kind": "average", "members": ["chronos", "tabpfn"]}


def test_run_backtest_of_a_ddnn_on_generated_data(
    conn: Conn, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The same fit with fewer days, members and epochs, and two blocks (the warm-up of the bands
    # and the window): quicker.
    monkeypatch.setattr(ddnn, "MIN_TRAIN_DAYS", 60)
    monkeypatch.setattr(ddnn, "MEMBERS", 2)
    monkeypatch.setattr(ddnn_net, "MAX_EPOCHS", 10)
    monkeypatch.setattr(walk_forward, "BLOCK_DAYS", 56)
    start, end = date(2025, 9, 15), date(2025, 9, 29)
    store(conn, history(start - timedelta(days=170), end))
    report = run_backtest(conn, start, end, tmp_path, ["ddnn"])
    text = report.read_text(encoding="utf-8")
    assert "14 days, 14 scored and 0 excluded" in text
    assert "## Epochs" in text
    assert "ddnn has its own band" in text
    assert "| ddnn vs epf_naive |" in text
    frame = pd.read_csv(report.with_name("forecasts.csv"))
    assert frame[["ddnn", "ddnn_p10", "ddnn_p90"]].notna().all().all()
    assert (frame["ddnn_p10"] <= frame["ddnn"]).all()
    assert (frame["ddnn"] <= frame["ddnn_p90"]).all()
    stored = conn.execute(
        "SELECT config FROM backtest_model WHERE model = 'ddnn' ORDER BY run_id DESC LIMIT 1"
    ).fetchone()
    assert stored is not None
    assert stored[0]["kind"] == "ddnn"
    assert stored[0]["settings"]["seeds"] == [0, 1]  # the members of this test
    assert stored[0]["settings"]["device"] in ("cpu", "cuda")


def test_the_leaderboard_reads_the_stored_prices(conn: Conn, tmp_path: Path) -> None:
    days = [date(2026, 3, 28), date(2026, 3, 29)]
    store(conn, history(days[0], days[-1] + timedelta(days=1), only=(PRICE,)))
    stamps = pd.date_range(
        day_bounds(days[0], MARKET_TZ)[0],
        day_bounds(days[-1], MARKET_TZ)[1],
        freq="15min",
        inclusive="left",
    )
    frame = pd.DataFrame({"ts_utc": stamps})
    frame["day"] = stamps.tz_convert(MARKET_TZ).date
    for model in ("lear", "epf_naive"):
        for suffix in ("", "_p10", "_p90"):
            frame[f"{model}{suffix}"] = 100.0
    folder = tmp_path / "run"
    folder.mkdir()
    header = "Run 1, git 0123456789ab, data cut-off 2100-01-01T00:00:00+00:00, data 0123456789ab"
    (folder / "report.md").write_text(header, encoding="utf-8")
    frame.to_csv(folder / "forecasts.csv", index=False)
    text = write_leaderboard(conn, [folder], tmp_path / "out").read_text(encoding="utf-8")
    # The spring day has 92 quarter-hours; both days have their prices.
    assert len(frame) == 96 + 92
    assert "on the 2 delivery days from 2026-03-28 to 2026-03-29" in text
