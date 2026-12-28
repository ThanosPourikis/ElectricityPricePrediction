"""Integration tests of the daily forecast and score jobs, with stand-ins for the pretrained models.

The weights are not available in CI, so Chronos-2 and TabPFN-2 are small fakes whose forecast
depends on every input.
"""

import json
import threading
import time
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import NoReturn, override

import numpy as np
import numpy.typing as npt
import pandas as pd
import psycopg
import pytest
from conftest import Database
from fake_chronos import FakePipeline
from fake_remote import ANSWER, install
from fake_tabpfn import FakeRegressor
from history import (
    FORECASTS,
    INPUTS,
    PRICE,
    WEATHER,
    history,
    later_vintages,
    snapshot,
    store,
    vintage,
)
from psycopg import sql
from pydantic import SecretStr

from epp.backtest.run import compute_forecasts
from epp.cli import main
from epp.config import Settings
from epp.errors import StoreError, WeightsLoadError
from epp.ingest import admie
from epp.jobs import forecast, score
from epp.jobs.export import run_export
from epp.models import chronos, tabpfn
from epp.slots import intervals
from epp.store.db import connect
from epp.store.forecasts import ForecastRun, LiveForecastError, replace_forecast
from epp.store.observations import Connection as Conn
from epp.timegrid import ISSUE_TZ, days_between, issue_time

pytestmark = pytest.mark.integration

DAY = date(2025, 11, 12)  # a Wednesday: the EPF naive forecast is the price of D-1
END = DAY + timedelta(days=1)
# Enough for the context of TabPFN-2 and the warm-up of the bands of a day in a window before DAY.
FIRST = DAY - timedelta(days=200)
_FORECAST = "SELECT ts_utc, p10, p50, p90 FROM forecast WHERE run_id = %s ORDER BY ts_utc"
_LOADS = (*FORECASTS, admie.LOAD_ISP_SERIES, admie.RES_ISP_SERIES)


@pytest.fixture(autouse=True)
def fakes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(chronos, "load_pipeline", FakePipeline)
    monkeypatch.setattr(tabpfn, "load_regressor", FakeRegressor)


@pytest.fixture(autouse=True)
def no_forecasts(conn: Conn) -> None:
    conn.execute("TRUNCATE forecast_run CASCADE")


def _without(*series: str) -> tuple[str, ...]:
    return tuple(s for s in INPUTS if s not in series)


def _stored(conn: Conn, run_id: int) -> pd.DataFrame:
    rows = conn.execute(_FORECAST, (run_id,)).fetchall()
    frame = pd.DataFrame(rows, columns=["ts_utc", "p10", "p50", "p90"])
    frame["ts_utc"] = pd.to_datetime(frame["ts_utc"], utc=True)
    return frame


def _fallback(conn: Conn, run_id: int) -> bool:
    row = conn.execute("SELECT fallback FROM forecast_run WHERE id = %s", (run_id,)).fetchone()
    assert row is not None
    return bool(row[0])


def _runs(conn: Conn) -> dict[str, tuple[int, bool]]:
    """Return the run id and the fallback flag of each stored model."""
    rows = conn.execute("SELECT model, id, fallback FROM forecast_run").fetchall()
    return {str(model): (int(run_id), bool(fallback)) for model, run_id, fallback in rows}


def _count(conn: Conn, table: str) -> int:
    query = sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(table))
    row = conn.execute(query).fetchone()
    assert row is not None
    return int(row[0])


def _backtest(conn: Conn, model: str, column: str) -> pd.DataFrame:
    """Return the backtest values of DAY, from a window that starts some days before it."""
    result = compute_forecasts(snapshot(conn), DAY - timedelta(days=10), END, [model])
    table = result.table[result.table["day"] == DAY]
    return pd.DataFrame(
        {
            "ts_utc": table["ts_utc"],
            "p10": table[f"{column}_p10"],
            "p50": table[column],
            "p90": table[f"{column}_p90"],
        }
    ).reset_index(drop=True)


def _assert_equal(found: pd.DataFrame, expected: pd.DataFrame) -> None:
    pd.testing.assert_frame_equal(found, expected, check_exact=True, check_dtype=False)


@pytest.mark.parametrize("model", forecast.MODELS)
def test_the_forecast_of_a_past_day_is_the_backtest_one(conn: Conn, model: str) -> None:
    # The prices of DAY and of the days after it are stored too.
    store(conn, history(FIRST, DAY + timedelta(days=3)))
    run_id = forecast.run_forecast(conn, DAY, model)
    assert not _fallback(conn, run_id)
    _assert_equal(_stored(conn, run_id), _backtest(conn, model, model))
    row = conn.execute(
        "SELECT issue_time, config->>'kind' FROM forecast_run WHERE id = %s", (run_id,)
    ).fetchone()
    assert row is not None
    assert row[0] == issue_time(DAY)
    assert row[1] in ("chronos", "tabpfn", "average")


def test_nothing_published_after_the_issue_time_changes_the_forecast(conn: Conn) -> None:
    store(conn, history(FIRST, DAY))
    store(conn, history(DAY, END, only=_without(PRICE)))
    before = _stored(conn, forecast.run_forecast(conn, DAY, "average_full"))
    late = issue_time(DAY) + timedelta(minutes=1)
    store(conn, later_vintages(DAY - timedelta(days=10), DAY + timedelta(days=2), late, 9000.0))
    after = _stored(conn, forecast.run_forecast(conn, DAY, "average_full"))
    _assert_equal(after, before)


def test_a_rerun_keeps_the_row_count(conn: Conn) -> None:
    store(conn, history(FIRST, END))
    forecast.run_forecast(conn, DAY, "chronos")
    run_id = forecast.run_forecast(conn, DAY, "chronos")
    assert _count(conn, "forecast_run") == 4  # chronos and the three baselines
    assert _count(conn, "forecast") == 4 * 96
    assert len(_stored(conn, run_id)) == 96


def test_only_a_forecast_made_before_the_gate_closure_is_scored(
    conn: Conn, caplog: pytest.LogCaptureFixture
) -> None:
    store(conn, history(FIRST, END))
    live = forecast.run_forecast(conn, DAY, "chronos")
    late = forecast.run_forecast(conn, DAY, "tabpfn")
    with pytest.raises(score.NotLiveError):
        score.run_score(conn, DAY)
    _made_at(conn, live, _closure() - timedelta(microseconds=1))
    _made_at(conn, late, _closure())
    score.run_score(conn, DAY)
    assert conn.execute("SELECT run_id FROM forecast_score").fetchall() == [(live,)]
    assert any("tabpfn on 2025-11-12 is not scored" in r.getMessage() for r in caplog.records)


def test_a_late_run_is_not_live_when_only_a_republished_price_is_stored(conn: Conn) -> None:
    store(conn, history(FIRST, DAY))
    store(conn, history(DAY, END, only=_without(PRICE)))
    run_id = forecast.run_forecast(conn, DAY, "chronos")
    _made_at(conn, run_id, issue_time(DAY) + timedelta(days=3))
    # The first version of the price file was missed.
    _constant(conn, PRICE, DAY, 50.0, issue_time(DAY) + timedelta(days=100))
    with pytest.raises(score.NotLiveError):
        score.run_score(conn, DAY)


def test_a_live_forecast_is_not_replaced_by_a_late_one(conn: Conn) -> None:
    store(conn, history(FIRST, END))
    live = forecast.run_forecast(conn, DAY, "chronos")
    _made_at(conn, live, _closure() - timedelta(hours=1))
    score.run_score(conn, DAY)
    before = _stored(conn, live)
    with pytest.raises(LiveForecastError):
        forecast.run_forecast(conn, DAY, "chronos")
    _assert_equal(_stored(conn, live), before)
    assert _count(conn, "forecast_score") == 1
    # A run made at the gate closure is not live, so it can be replaced.
    _made_at(conn, live, _closure())
    assert forecast.run_forecast(conn, DAY, "chronos") != live
    assert _count(conn, "forecast_score") == 0


def test_a_live_forecast_is_replaced_by_a_live_one(conn: Conn) -> None:
    day = date(2099, 1, 1)
    first = replace_forecast(conn, _run(day), _values(day, 1.0))
    assert replace_forecast(conn, _run(day), _values(day, 2.0)) != first
    assert _count(conn, "forecast_run") == 1


def test_a_live_forecast_is_not_replaced_by_a_fallback(conn: Conn) -> None:
    day = datetime.now(UTC).date() + timedelta(days=5)  # its gate closure is still to come
    kept = replace_forecast(conn, _run(day), _values(day, 1.0))
    with pytest.raises(LiveForecastError, match="not a fallback"):
        replace_forecast(conn, replace(_run(day), fallback=True), _values(day, 2.0))
    assert _count(conn, "forecast_run") == 1
    assert (_stored(conn, kept)["p50"] == 1.0).all()


def test_a_live_fallback_is_replaced_by_a_fallback_and_by_a_forecast(conn: Conn) -> None:
    day = datetime.now(UTC).date() + timedelta(days=5)
    fallback = replace(_run(day), fallback=True)
    replace_forecast(conn, fallback, _values(day, 1.0))
    replace_forecast(conn, fallback, _values(day, 2.0))
    run_id = replace_forecast(conn, _run(day), _values(day, 3.0))
    assert not _fallback(conn, run_id)


def test_the_naive_step_stores_the_fallback_without_running_the_model(
    conn: Conn, monkeypatch: pytest.MonkeyPatch
) -> None:
    store(conn, history(FIRST, END))

    def never() -> NoReturn:
        msg = "the model ran"
        raise AssertionError(msg)

    monkeypatch.setattr(chronos, "load_pipeline", never)
    monkeypatch.setattr(tabpfn, "load_regressor", never)
    run_id = forecast.run_forecast(conn, DAY, "average_full", naive=True)
    assert _fallback(conn, run_id)
    expected = compute_forecasts(snapshot(conn), DAY, END, live=True).table
    assert (_stored(conn, run_id)["p50"].to_numpy() == expected["epf_naive"].to_numpy()).all()
    runs = _runs(conn)
    assert {model: fallback for model, (_, fallback) in runs.items()} == {
        "average_full": True,
        "epf_naive": False,
        "yesterday": False,
        "last_week": False,
    }
    _assert_equal(_stored(conn, runs["epf_naive"][0]), _stored(conn, run_id))


def _run(day: date) -> ForecastRun:
    return ForecastRun(
        model="chronos",
        delivery_day=day,
        issue_time=issue_time(day),
        data_cutoff=issue_time(day),
        fallback=False,
        git_sha="abc",
        git_dirty=False,
        lock_sha256="def",
        config={},
    )


def _values(day: date, value: float) -> pd.DataFrame:
    return pd.DataFrame({"ts_utc": intervals(day), "p10": value, "p50": value, "p90": value})


@pytest.mark.parametrize("stored_before", [True, False])
def test_a_rerun_that_waits_for_a_live_one_does_not_replace_it(
    conn: Conn, database: Database, monkeypatch: pytest.MonkeyPatch, stored_before: bool
) -> None:
    """A writes before the gate closure and commits after it; B starts in between."""
    closure = datetime.now(ISSUE_TZ) + timedelta(seconds=3)
    day = closure.date() + timedelta(days=1)
    monkeypatch.setattr(admie, "GATE_CLOSURE_TIME", closure.time())
    settings = Settings(database_url=SecretStr(database.url))
    errors: list[Exception] = []

    def late() -> None:
        with connect(settings) as other:
            try:
                replace_forecast(other, _run(day), _values(day, 2.0))
            except LiveForecastError as exc:
                errors.append(exc)

    if stored_before:
        replace_forecast(conn, _run(day), _values(day, 0.0))
    with conn.transaction():
        live = replace_forecast(conn, _run(day), _values(day, 1.0))
        time.sleep(4)  # past the gate closure
        thread = threading.Thread(target=late)
        thread.start()
        time.sleep(1)
        assert thread.is_alive()  # waiting for the lock
    thread.join(timeout=30)
    assert len(errors) == 1
    rows = conn.execute(
        "SELECT DISTINCT r.id, f.p50 FROM forecast_run r JOIN forecast f ON f.run_id = r.id"
    ).fetchall()
    assert rows == [(live, 1.0)]


def test_a_device_out_of_memory_gives_the_epf_naive_forecast(
    conn: Conn, monkeypatch: pytest.MonkeyPatch
) -> None:
    import torch  # noqa: PLC0415

    class Full(FakePipeline):
        @override
        def predict_quantiles(self, *_args: object, **_kwargs: object) -> NoReturn:
            raise torch.OutOfMemoryError

    monkeypatch.setattr(chronos, "load_pipeline", Full)
    store(conn, history(FIRST, END))
    assert _fallback(conn, forecast.run_forecast(conn, DAY, "chronos"))


def test_a_missing_input_falls_back_to_the_epf_naive_forecast(conn: Conn) -> None:
    store(conn, history(FIRST, DAY))
    store(conn, history(DAY, END, only=_without(PRICE, *_LOADS)))
    run_id = forecast.run_forecast(conn, DAY, "average")
    assert _fallback(conn, run_id)
    _assert_equal(_stored(conn, run_id), _backtest(conn, "average", "epf_naive"))


def test_an_average_leaves_out_the_member_that_fell_back(conn: Conn) -> None:
    store(conn, history(FIRST, DAY))
    store(conn, history(DAY, END, only=_without(PRICE, *WEATHER)))
    run_id = forecast.run_forecast(conn, DAY, "average_full")
    assert not _fallback(conn, run_id)
    stored = _stored(conn, run_id)
    np.testing.assert_array_equal(stored["p50"], _backtest(conn, "chronos", "chronos")["p50"])
    runs = _runs(conn)
    assert {model for model, (_, fallback) in runs.items() if fallback} == {"tabpfn_full"}
    np.testing.assert_array_equal(
        _stored(conn, runs["tabpfn_full"][0])["p50"], _stored(conn, runs["epf_naive"][0])["p50"]
    )


@pytest.mark.parametrize("model", ["chronos", "average"])
def test_weights_that_cannot_be_loaded_give_the_epf_naive_forecast(
    conn: Conn, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, model: str
) -> None:
    def fail() -> FakePipeline:
        msg = "cannot load Chronos-2: OSError: no weights"
        raise WeightsLoadError(msg)

    monkeypatch.setattr(chronos, "load_pipeline", fail)
    store(conn, history(FIRST, END))
    run_id = forecast.run_forecast(conn, DAY, model)
    assert _fallback(conn, run_id)
    assert any(r.levelname == "ERROR" and "cannot forecast" in r.message for r in caplog.records)
    naive = compute_forecasts(snapshot(conn), DAY, END).table
    np.testing.assert_array_equal(_stored(conn, run_id)["p50"], naive["epf_naive"])
    assert set(_runs(conn)) == {model, "epf_naive", "yesterday", "last_week"}
    assert not _runs(conn)["epf_naive"][1]


def test_a_programming_error_is_not_turned_into_a_fallback(
    conn: Conn, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail() -> FakePipeline:
        raise TypeError

    monkeypatch.setattr(chronos, "load_pipeline", fail)
    store(conn, history(FIRST, END))
    with pytest.raises(TypeError):
        forecast.run_forecast(conn, DAY, "chronos")
    assert _count(conn, "forecast_run") == 0


def test_without_the_reference_prices_there_is_no_forecast(conn: Conn) -> None:
    store(conn, history(FIRST, DAY, only=_without(PRICE)))
    with pytest.raises(forecast.NoForecastError):
        forecast.run_forecast(conn, DAY, "chronos")
    assert _count(conn, "forecast_run") == 0


@pytest.mark.parametrize(("day", "count"), [(date(2026, 3, 29), 92), (date(2025, 10, 26), 100)])
def test_a_clock_change_day_has_every_real_quarter_hour(conn: Conn, day: date, count: int) -> None:
    store(conn, history(day - timedelta(days=100), day + timedelta(days=1)))
    run_id = forecast.run_forecast(conn, day, "chronos")
    assert list(_stored(conn, run_id)["ts_utc"]) == list(intervals(day))
    assert _count(conn, "forecast") == 4 * count


_ALL = {"average_full", "chronos", "tabpfn_full", "epf_naive", "yesterday", "last_week"}
_BASELINES = {"yesterday", "last_week", "epf_naive"}


def test_every_model_of_one_computation_is_stored(
    conn: Conn, monkeypatch: pytest.MonkeyPatch
) -> None:
    loaded: list[str] = []

    def pipeline() -> FakePipeline:
        loaded.append("chronos")
        return FakePipeline()

    def regressor() -> FakeRegressor:
        loaded.append("tabpfn")
        return FakeRegressor()

    monkeypatch.setattr(chronos, "load_pipeline", pipeline)
    monkeypatch.setattr(tabpfn, "load_regressor", regressor)
    store(conn, history(FIRST, END))
    run_id = forecast.run_forecast(conn, DAY, "average_full")
    assert loaded == ["chronos", "tabpfn"]
    runs = _runs(conn)
    assert set(runs) == _ALL
    assert runs["average_full"] == (run_id, False)
    assert not any(fallback for _, fallback in runs.values())
    for model in ("average_full", "chronos", "tabpfn_full"):
        _assert_equal(_stored(conn, runs[model][0]), _backtest(conn, model, model))
    for model in ("epf_naive", "yesterday", "last_week"):
        expected = _backtest(conn, "average_full", model)
        expected["p10"] = np.minimum(expected["p10"], expected["p50"])
        expected["p90"] = np.maximum(expected["p90"], expected["p50"])
        _assert_equal(_stored(conn, runs[model][0]), expected)
    kinds = conn.execute("SELECT model, config->>'kind' FROM forecast_run").fetchall()
    assert {str(model): str(kind) for model, kind in kinds} == {
        "average_full": "average",
        "chronos": "chronos",
        "tabpfn_full": "tabpfn",
        "epf_naive": "baseline",
        "yesterday": "baseline",
        "last_week": "baseline",
    }


def _open_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    """Move every gate closure into the future: a run made now is live."""
    monkeypatch.setattr(admie, "gate_closure", lambda _: datetime(2100, 1, 1, tzinfo=UTC))


def test_a_rerun_before_the_gate_replaces_every_model(
    conn: Conn, monkeypatch: pytest.MonkeyPatch
) -> None:
    _open_gate(monkeypatch)
    store(conn, history(FIRST, END))
    forecast.run_forecast(conn, DAY, "average_full")
    first = _runs(conn)
    forecast.run_forecast(conn, DAY, "average_full")
    second = _runs(conn)
    assert set(second) == _ALL
    assert not {run_id for run_id, _ in first.values()} & {i for i, _ in second.values()}
    assert _count(conn, "forecast") == 6 * 96
    # A fallback never replaces the live forecast of the model, but the baselines are stored.
    with pytest.raises(LiveForecastError, match="average_full"):
        forecast.run_forecast(conn, DAY, "average_full", naive=True)
    third = _runs(conn)
    assert third["average_full"] == second["average_full"]
    assert third["chronos"] == second["chronos"]
    assert third["epf_naive"] != second["epf_naive"]


def test_a_kept_run_does_not_stop_the_others(conn: Conn, caplog: pytest.LogCaptureFixture) -> None:
    store(conn, history(FIRST, END))
    forecast.run_forecast(conn, DAY, "average_full")
    first = _runs(conn)
    _made_at(conn, first["chronos"][0], _closure() - timedelta(hours=1))
    run_id = forecast.run_forecast(conn, DAY, "average_full")
    second = _runs(conn)
    assert second["average_full"][0] == run_id
    assert [m for m in _ALL if second[m] == first[m]] == ["chronos"]
    assert any(
        r.levelname == "WARNING" and "the chronos forecast" in r.getMessage()
        for r in caplog.records
    )
    # The asked model is the kept one: the others are stored, then the error is raised.
    _made_at(conn, run_id, _closure() - timedelta(hours=1))
    with pytest.raises(LiveForecastError, match="average_full"):
        forecast.run_forecast(conn, DAY, "average_full")
    third = _runs(conn)
    assert {m for m in _ALL if third[m] == second[m]} == {"chronos", "average_full"}


def test_every_stored_model_of_a_day_is_scored_and_exported_without_the_price_copies(
    conn: Conn, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _open_gate(monkeypatch)
    store(conn, history(FIRST, END))
    run_id = forecast.run_forecast(conn, DAY, "average_full")
    score.run_score(conn, DAY)
    scored = conn.execute(
        "SELECT r.model, s.rmae FROM forecast_score s JOIN forecast_run r ON r.id = s.run_id"
    ).fetchall()
    assert {str(model) for model, _ in scored} == _ALL
    assert dict(scored)["epf_naive"] == 1.0
    run_export(conn, tmp_path, with_actuals=False)
    files = {p.name: p.read_text() for p in tmp_path.iterdir()}
    exported = _ALL - _BASELINES
    assert set(json.loads(files["live-index.json"])["models"]) == exported
    live = json.loads(files[f"live-average_full-{DAY.year}.json"])
    assert [d["day"] for d in live["days"]] == [DAY.isoformat()]
    stored = [round(float(v), 2) for v in _stored(conn, run_id)["p50"]]
    assert [v for v in live["p50"] if v is not None] == stored
    assert {s["model"] for s in json.loads(files["scores.json"])["scores"]} == _ALL
    assert json.loads(files["status.json"])["fallback_days"] == []
    for name in _BASELINES:
        assert f"live-{name}-{DAY.year}.json" not in files


def _constant(
    conn: Conn, series: str, day: date, value: float, issued_at: datetime | None = None
) -> None:
    issued_at = issued_at or issue_time(day) - timedelta(hours=19)
    store(conn, vintage(series, day, issued_at, lambda _i: value))


def _day_price(conn: Conn, value: float) -> None:
    """Store the price of DAY itself, published after its forecast is issued."""
    _constant(conn, PRICE, DAY, value, _published())


def _published(day: date = DAY) -> datetime:
    """Return when ``history`` and ``_constant`` publish the price of ``day``: 14:20 on D-1."""
    return issue_time(day) + timedelta(hours=4, minutes=20)


def _closure() -> datetime:
    return admie.gate_closure(DAY)


def _made_at(conn: Conn, run_id: int, moment: datetime) -> None:
    conn.execute("UPDATE forecast_run SET created_at = %s WHERE id = %s", (moment, run_id))


def _reference_prices(conn: Conn, value: float) -> None:
    """Store the prices of D-1 and D-7 of DAY: the EPF naive forecast needs both to be known."""
    for back in (1, 7):
        _constant(conn, PRICE, DAY - timedelta(days=back), value)


def _forecast_by_hand(conn: Conn) -> int:
    """Store a forecast of DAY: P10 95; P50 104 and P90 105 on one half, 97 and 98 on the other."""
    row = conn.execute(
        "INSERT INTO forecast_run (model, delivery_day, issue_time, data_cutoff, fallback, "
        "git_sha, git_dirty, lock_sha256, config) "
        "VALUES ('chronos', %s, %s, %s, false, 'a', false, 'b', '{}') RETURNING id",
        (DAY, issue_time(DAY), datetime.now(UTC)),
    ).fetchone()
    assert row is not None
    _made_at(conn, row[0], issue_time(DAY))
    for i, ts in enumerate(intervals(DAY)):
        p50, p90 = (104.0, 105.0) if i < 48 else (97.0, 98.0)
        conn.execute("INSERT INTO forecast VALUES (%s, %s, 95, %s, %s)", (row[0], ts, p50, p90))
    return int(row[0])


def test_the_score_matches_a_calculation_by_hand(conn: Conn) -> None:
    _reference_prices(conn, 90.0)
    _day_price(conn, 100.0)
    run_id = _forecast_by_hand(conn)
    score.run_score(conn, DAY)
    score.run_score(conn, DAY)  # an upsert
    row = conn.execute(
        "SELECT mae, naive_mae, rmae, pinball_loss, coverage FROM forecast_score WHERE run_id = %s",
        (run_id,),
    ).fetchone()
    assert row is not None
    # MAE: |104 - 100| and |97 - 100|. The naive is 90 and the price 100. Pinball: P10 95 loses
    # 0.1 * 5 = 0.5; P90 105 loses 0.1 * 5 = 0.5 and P90 98 loses 0.9 * 2 = 1.8. So the halves
    # have (0.5 + 0.5) / 2 = 0.5 and (0.5 + 1.8) / 2 = 1.15. Only the first holds the price.
    assert row == pytest.approx((3.5, 10.0, 0.35, 0.825, 50.0))
    assert _count(conn, "forecast_score") == 1


def test_rmae_is_null_when_the_naive_forecast_is_exact(conn: Conn) -> None:
    _reference_prices(conn, 100.0)
    _day_price(conn, 100.0)
    _forecast_by_hand(conn)
    score.run_score(conn, DAY)
    row = conn.execute("SELECT naive_mae, rmae FROM forecast_score").fetchone()
    assert row == (0.0, None)


def test_scoring_needs_a_forecast_and_the_published_prices(conn: Conn) -> None:
    with pytest.raises(score.NothingToScoreError):
        score.run_score(conn, DAY)
    _reference_prices(conn, 90.0)
    _forecast_by_hand(conn)
    with pytest.raises(score.PricesNotPublishedError, match="96 quarter-hours"):
        score.run_score(conn, DAY)
    assert _count(conn, "forecast_score") == 0


def test_the_fallback_band_is_widened_to_hold_the_naive_forecast(conn: Conn) -> None:
    # Prices rise by 10 every day, so every past error of the naive forecast is positive, and no
    # load forecast of DAY is stored.
    for offset, day in enumerate(days_between(FIRST, DAY)):
        _constant(conn, PRICE, day, 10.0 * offset)
    run_id = forecast.run_forecast(conn, DAY, "chronos")
    assert _fallback(conn, run_id)
    stored = _stored(conn, run_id)
    band = compute_forecasts(snapshot(conn), DAY, END, live=True).table
    assert (band["epf_naive_p10"] > band["epf_naive"]).all()
    np.testing.assert_array_equal(stored["p10"], stored["p50"])
    np.testing.assert_array_equal(stored["p50"], band["epf_naive"])
    np.testing.assert_array_equal(stored["p90"], band["epf_naive_p90"])


def test_an_unsorted_band_of_a_model_is_not_stored(
    conn: Conn, monkeypatch: pytest.MonkeyPatch
) -> None:
    def unsorted(
        _pipeline: object, _past: object, _target: object, known: npt.NDArray[np.float64], _: object
    ) -> npt.NDArray[np.float64]:
        return np.tile([3.0, 2.0, 1.0], (len(known), 1))

    monkeypatch.setattr(chronos, "forecast_day", unsorted)
    store(conn, history(FIRST, END))
    with pytest.raises(StoreError, match="CheckViolation"):
        forecast.run_forecast(conn, DAY, "chronos")
    assert _count(conn, "forecast_run") == 0


def test_migration_of_the_forecasts_down_then_up(database: Database) -> None:
    tables = ("forecast_run", "forecast", "forecast_score")
    # The unit series, the jobs role, then these tables.
    assert database.dbmate("down") == 0
    assert database.dbmate("down") == 0
    assert database.dbmate("down") == 0
    with psycopg.connect(database.url) as connection:
        for table in tables:
            row = connection.execute("SELECT to_regclass(%s)", (table,)).fetchone()
            assert row == (None,)
        row = connection.execute("SELECT to_regclass('backtest_run')").fetchone()
        assert row is not None
        assert row[0] is not None
    assert database.dbmate("up") == 0
    with psycopg.connect(database.url) as connection:
        for table in tables:
            query = sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(table))
            assert connection.execute(query).fetchone() == (0,)


@pytest.mark.parametrize("fails", [False, True])
def test_a_forecast_on_another_machine_is_stored_and_a_failed_one_stores_nothing(
    conn: Conn,
    database: Database,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    fails: bool,
) -> None:
    store(conn, history(FIRST, END))
    install(monkeypatch, tmp_path, "ssh", "raise SystemExit(255)\n" if fails else ANSWER)
    monkeypatch.setenv("EPP_DATABASE_URL", database.url)
    monkeypatch.setenv("EPP_FORECAST_SSH_HOST", "user@desktop")
    code = main(["forecast", "--day", str(DAY), "--model", "average_full", "--on", "desktop"])
    assert code == int(fails)
    if fails:
        assert _count(conn, "forecast_run") == 0
        assert _count(conn, "forecast") == 0
        return
    row = conn.execute(
        "SELECT id, fallback, config FROM forecast_run WHERE model = 'average_full'"
    ).fetchone()
    assert row is not None
    run_id, fallback, config = row
    assert not fallback
    assert (config["forecast_on"], config["gpu"]) == ("desktop", "Fake GPU")
    assert _stored(conn, run_id)[["p10", "p50", "p90"]].drop_duplicates().to_numpy().tolist() == [
        [10.0, 20.0, 30.0]
    ]
