"""Integration tests of the website export. The stored forecasts are made up."""

import json
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import TypedDict

import numpy as np
import pandas as pd
import pytest
from conftest import Database
from history import PRICE, history, store
from pydantic import SecretStr

from epp.backtest.leaderboard import LeaderboardError
from epp.config import Settings
from epp.errors import StoreError
from epp.ingest import admie
from epp.jobs.export import ExportError, Forecasts, Scores, Status, run_export
from epp.slots import intervals
from epp.store.db import connect, consistent_read
from epp.store.forecasts import ForecastRun, Score, replace_forecast, upsert_scores
from epp.store.observations import Connection as Conn
from epp.timegrid import issue_time

pytestmark = pytest.mark.integration

AUTUMN = date(2025, 10, 26)  # 100 quarter-hours
NORMAL = date(2025, 11, 12)
FALLBACK = date(2025, 11, 13)
SPRING = date(2026, 3, 29)  # 92 quarter-hours


class Documents(TypedDict):
    forecasts: Forecasts
    scores: Scores
    status: Status


@pytest.fixture(autouse=True)
def no_forecasts(conn: Conn) -> None:
    conn.execute("TRUNCATE forecast_run CASCADE")


def _prices(conn: Conn, *days: date) -> None:
    """Store made-up prices of each day and of the eight days before it."""
    wanted = sorted({day - timedelta(days=back) for day in days for back in range(9)})
    for day in wanted:
        store(conn, history(day, day + timedelta(days=1), seed=day.toordinal(), only=(PRICE,)))


def _price_values(conn: Conn) -> set[float]:
    return {float(row[0]) for row in conn.execute("SELECT value FROM observation").fetchall()}


def _run(
    conn: Conn,
    day: date,
    *,
    model: str = "average_full",
    fallback: bool = False,
    p50: np.ndarray | None = None,
) -> int:
    stamps = intervals(day)
    middle = 1000.0 + np.arange(len(stamps)) if p50 is None else p50
    values = pd.DataFrame(
        {"ts_utc": stamps, "p10": middle - 1.5, "p50": middle, "p90": middle + 1.5}
    )
    run = ForecastRun(
        model=model,
        delivery_day=day,
        issue_time=issue_time(day),
        data_cutoff=issue_time(day),
        fallback=fallback,
        git_sha="abc",
        git_dirty=False,
        lock_sha256="def",
        config={},
    )
    return replace_forecast(conn, run, values)


def _made_at(conn: Conn, run_id: int, moment: datetime) -> None:
    conn.execute("UPDATE forecast_run SET created_at = %s WHERE id = %s", (moment, run_id))


def _score(mae: float = 3.25) -> Score:
    return Score(mae=mae, naive_mae=6.5, rmae=0.5, pinball_loss=1.125, coverage=81.25)


def _export(conn: Conn, directory: Path, *, with_actuals: bool = False) -> Documents:
    run_export(conn, directory, with_actuals=with_actuals)
    return {
        "forecasts": json.loads((directory / "forecasts.json").read_text()),
        "scores": json.loads((directory / "scores.json").read_text()),
        "status": json.loads((directory / "status.json").read_text()),
    }


def _numbers(value: object) -> Iterator[float]:
    if isinstance(value, dict):
        for item in value.values():
            yield from _numbers(item)
    elif isinstance(value, list):
        for item in value:
            yield from _numbers(item)
    elif isinstance(value, float):
        yield value


def test_every_day_has_its_quarter_hours_and_only_the_site_model(
    conn: Conn, tmp_path: Path
) -> None:
    _prices(conn, AUTUMN, NORMAL, SPRING)
    for day in (SPRING, AUTUMN, NORMAL):
        _run(conn, day)
    _run(conn, NORMAL, model="chronos")
    _run(conn, NORMAL + timedelta(days=1), model="chronos")
    found = _export(conn, tmp_path)["forecasts"]
    assert found["model"] == "average_full"
    assert [d["day"] for d in found["days"]] == ["2025-10-26", "2025-11-12", "2026-03-29"]
    assert [len(d["points"]) for d in found["days"]] == [100, 96, 92]
    assert found["days"][0]["points"][0]["ts"] == "2025-10-25T22:00:00Z"
    assert found["days"][1]["points"][0]["p50"] == 1000.0


def test_without_the_flag_no_actual_price_is_anywhere(
    conn: Conn, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    _prices(conn, NORMAL, FALLBACK)
    normal = _run(conn, NORMAL)
    # A fallback forecast is the EPF naive: the prices of the day before, copied.
    rows = conn.execute(
        "SELECT value FROM observation WHERE ts_utc >= %s AND ts_utc < %s ORDER BY ts_utc",
        (intervals(NORMAL)[0], intervals(FALLBACK)[0]),
    ).fetchall()
    fallback = _run(conn, FALLBACK, fallback=True, p50=np.array([row[0] for row in rows]))
    upsert_scores(conn, {normal: _score(), fallback: _score(4.75)})
    for run_id, day in ((normal, NORMAL), (fallback, FALLBACK)):
        _made_at(conn, run_id, issue_time(day))
    prices = _price_values(conn)

    found = _export(conn, tmp_path)
    assert [d["day"] for d in found["forecasts"]["days"]] == [NORMAL.isoformat()]
    assert not prices & set(_numbers(found))
    assert '"actual"' not in "".join(p.read_text() for p in tmp_path.iterdir())
    assert found["status"]["fallback_days"] == [FALLBACK.isoformat()]
    assert [(s["day"], s["fallback"]) for s in found["scores"]["scores"]] == [
        (NORMAL.isoformat(), False),
        (FALLBACK.isoformat(), True),
    ]
    assert any(
        "a fallback forecast repeats actual prices" in r.getMessage() for r in caplog.records
    )

    found = _export(conn, tmp_path, with_actuals=True)
    days = found["forecasts"]["days"]
    assert [d["fallback"] for d in days] == [False, True]
    assert all(point["actual"] in prices for d in days for point in d["points"])
    assert any("includes actual HEnEx prices" in r.getMessage() for r in caplog.records)


def test_a_day_without_prices_or_score_has_neither(conn: Conn, tmp_path: Path) -> None:
    _run(conn, NORMAL)
    for with_actuals in (False, True):
        found = _export(conn, tmp_path, with_actuals=with_actuals)
        assert "actual" not in found["forecasts"]["days"][0]["points"][0]
        assert found["scores"]["scores"] == []


def test_a_forecast_made_afterwards_gets_no_actual_prices(conn: Conn, tmp_path: Path) -> None:
    _prices(conn, NORMAL, FALLBACK)
    _made_at(conn, _run(conn, NORMAL), admie.gate_closure(NORMAL) - timedelta(seconds=1))
    _made_at(conn, _run(conn, FALLBACK), admie.gate_closure(FALLBACK))
    live, late = _export(conn, tmp_path, with_actuals=True)["forecasts"]["days"]
    assert (live["live"], late["live"]) == (True, False)
    assert all("actual" in point for point in live["points"])
    assert not any("actual" in point for point in late["points"])


def test_a_fallback_made_afterwards_is_not_exported(conn: Conn, tmp_path: Path) -> None:
    _made_at(conn, _run(conn, FALLBACK, fallback=True), admie.gate_closure(FALLBACK))
    found = _export(conn, tmp_path, with_actuals=True)
    assert found["forecasts"]["days"] == []
    assert found["status"]["fallback_days"] == [FALLBACK.isoformat()]


def test_made_at_and_live_follow_the_gate_closure(conn: Conn, tmp_path: Path) -> None:
    run_id = _run(conn, NORMAL)
    closure = admie.gate_closure(NORMAL)
    for made, live in ((closure - timedelta(microseconds=1), True), (closure, False)):
        _made_at(conn, run_id, made)
        day = _export(conn, tmp_path)["forecasts"]["days"][0]
        assert (day["live"], datetime.fromisoformat(day["made_at"])) == (live, made)
        assert datetime.fromisoformat(day["issued_at"]) == issue_time(NORMAL)


def test_only_the_recent_days_are_exported(conn: Conn, tmp_path: Path) -> None:
    for back in range(16):
        _run(conn, NORMAL - timedelta(days=back), fallback=back == 15)
    found = _export(conn, tmp_path, with_actuals=True)
    assert len(found["forecasts"]["days"]) == 14
    assert found["status"]["fallback_days"] == []


def test_the_status_has_the_last_retrieval_and_forecast(conn: Conn, tmp_path: Path) -> None:
    _prices(conn, NORMAL)
    made = datetime(2025, 11, 11, 9, tzinfo=UTC)
    _made_at(conn, _run(conn, NORMAL), made)
    row = conn.execute("SELECT max(retrieved_at) FROM observation").fetchone()
    assert row is not None
    status = _export(conn, tmp_path)["status"]
    henex = status["sources"]["henex"]["last_ingest_at"]
    assert henex is not None
    assert datetime.fromisoformat(henex) == row[0]
    assert status["sources"]["admie"] == {"last_ingest_at": None}
    assert status["last_forecast_at"] is not None
    assert datetime.fromisoformat(status["last_forecast_at"]) == made


def test_an_empty_database_gives_empty_documents(conn: Conn, tmp_path: Path) -> None:
    found = _export(conn, tmp_path, with_actuals=True)
    assert found["forecasts"]["days"] == []
    assert found["scores"]["scores"] == []
    assert found["status"]["last_forecast_at"] is None
    assert found["status"]["fallback_days"] == []
    assert found["status"]["sources"] == {
        "henex": {"last_ingest_at": None},
        "admie": {"last_ingest_at": None},
        "openmeteo": {"last_ingest_at": None},
    }


def test_a_failing_check_leaves_the_old_files(conn: Conn, tmp_path: Path) -> None:
    run_id = _run(conn, NORMAL)
    _export(conn, tmp_path)
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    conn.execute(
        "DELETE FROM forecast WHERE run_id = %s AND ts_utc = %s", (run_id, intervals(NORMAL)[7])
    )
    with pytest.raises(ExportError, match="95 intervals"):
        run_export(conn, tmp_path)
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir()} == before


def test_the_read_transaction_sees_one_state_and_cannot_write(
    conn: Conn, database: Database
) -> None:
    count = "SELECT count(*) FROM forecast_run"
    with connect(Settings(database_url=SecretStr(database.url))) as writer:
        with consistent_read(conn):
            assert conn.execute(count).fetchone() == (0,)
            _run(writer, NORMAL)
            assert conn.execute(count).fetchone() == (0,)
        assert conn.execute(count).fetchone() == (1,)
    with pytest.raises(StoreError, match="ReadOnly"), consistent_read(conn):
        conn.execute("DELETE FROM forecast_run")


def _recorded_run(folder: Path, first: date, days: int, models: dict[str, float]) -> Path:
    """Write the folder of a backtest run: each model misses the price by its number."""
    folder.mkdir()
    header = "Run 1, git abc, data cut-off 2099-01-01T00:00:00+00:00, data def"
    (folder / "report.md").write_text(header + "\n", encoding="utf-8")
    rows = []
    for day in (first + timedelta(days=n) for n in range(days)):
        for ts in intervals(day):
            row: dict[str, object] = {"day": day.isoformat(), "ts_utc": ts.isoformat()}
            for model, miss in models.items():
                row |= {model: 100 + miss, f"{model}_p10": 90.0, f"{model}_p90": 110.0}
            rows.append(row)
    pd.DataFrame(rows).to_csv(folder / "forecasts.csv", index=False)
    return folder


def test_the_leaderboard_scores_the_unseen_days_of_the_runs(conn: Conn, tmp_path: Path) -> None:
    first = date(2025, 10, 31)  # before the scope: not scored
    for day in (first, date(2025, 11, 1), date(2025, 11, 2)):
        price = 500.0 if day == first else 100.0
        rows = history(day, day + timedelta(days=1), only=(PRICE,))
        store(conn, ((r[0], r[1], r[2], price, *r[4:]) for r in rows))
    a = _recorded_run(tmp_path / "a", first, 3, {"epf_naive": 8.0, "lear": 2.0})
    # Every backtest run has the baselines: without the flag they show which days fell back.
    b = _recorded_run(tmp_path / "b", first, 3, {"epf_naive": 8.0, "chronos": 4.0})
    site = tmp_path / "site"
    run_export(conn, site, leaderboard_runs=[a, b])
    found = json.loads((site / "leaderboard.json").read_text())
    assert found["window"]["start"] == "2025-11-01"
    assert found["window"]["end"] == "2025-11-03"
    assert [(r["model"], r["days"], r["mae"], r["rmae"]) for r in found["rows"]] == [
        ("lear", 2, 2.0, 0.25),
        ("chronos", 2, 4.0, 0.5),
        ("epf_naive", 2, 8.0, 1.0),
    ]
    assert found["rows"][0]["coverage"] == 100.0
    # Without the runs the file is left as it is.
    before = (site / "leaderboard.json").read_bytes()
    run_export(conn, site)
    assert (site / "leaderboard.json").read_bytes() == before


def test_a_bad_leaderboard_run_replaces_nothing(conn: Conn, tmp_path: Path) -> None:
    site = tmp_path / "site"
    with pytest.raises(LeaderboardError, match="cannot read the run"):
        run_export(conn, site, leaderboard_runs=[tmp_path / "missing"])
    assert not site.exists()
