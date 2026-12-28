"""Integration tests of the chart files of the website export. All values are made up."""

import json
from collections.abc import Iterator, Sequence
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import pytest
from history import HENEX, PRICE, history, later_vintages, store

from epp.backtest.leaderboard import LeaderboardError
from epp.ingest import admie, henex, openmeteo
from epp.jobs import charts
from epp.jobs.export import ExportError, run_export
from epp.slots import intervals
from epp.store.observations import Connection as Conn
from epp.timegrid import issue_time

pytestmark = pytest.mark.integration

SPRING = date(2025, 3, 30)  # hourly prices, 92 quarter-hours
AUTUMN = date(2024, 10, 27)  # hourly prices, 100 quarter-hours
NOVEMBER = date(2025, 11, 2)
# Added to every HEnEx value, so that it cannot be mistaken for another number.
MARK = 7000.0
LOAD_FORECAST = admie.LOAD_FORECAST_SERIES
TEMPERATURE = openmeteo.SERIES_IDS[0]


def _store_marked(conn: Conn, first: date, end: date, series: Sequence[str]) -> None:
    rows = history(first, end, only=series)
    store(
        conn,
        ((r[0], r[1], r[2], r[3] + MARK, *r[4:]) if r[0].startswith("henex.") else r for r in rows),
    )


def _read(directory: Path, name: str) -> dict[str, object]:
    found = json.loads((directory / f"{name}.json").read_text())
    assert isinstance(found, dict)
    return dict[str, object](found)


def _names(directory: Path) -> set[str]:
    return {path.stem for path in directory.iterdir()}


def _numbers(value: object) -> Iterator[float]:
    if isinstance(value, dict):
        for item in value.values():
            yield from _numbers(item)
    elif isinstance(value, list):
        for item in value:
            yield from _numbers(item)
    elif isinstance(value, int | float):
        yield value


def _recorded_run(folder: Path, first: date, days: int, models: dict[str, float]) -> Path:
    """Write the folder of a backtest run: each model forecasts its number in every interval."""
    folder.mkdir()
    header = "Run 1, git abc, data cut-off 2099-01-01T00:00:00+00:00, data def"
    (folder / "report.md").write_text(header + "\n", encoding="utf-8")
    rows = []
    for day in (first + timedelta(days=n) for n in range(days)):
        for ts in intervals(day):
            row: dict[str, object] = {"day": day.isoformat(), "ts_utc": ts.isoformat()}
            for model, value in models.items():
                row |= {model: value, f"{model}_p10": 90.0, f"{model}_p90": 110.0}
            rows.append(row)
    pd.DataFrame(rows).to_csv(folder / "forecasts.csv", index=False)
    return folder


def _constant_prices(conn: Conn, first: date, end: date, price: float) -> None:
    rows = history(first, end, only=(PRICE,))
    store(conn, ((r[0], r[1], r[2], price, *r[4:]) for r in rows))


def test_without_the_flag_no_henex_value_is_in_any_file(conn: Conn, tmp_path: Path) -> None:
    _store_marked(
        conn, NOVEMBER, NOVEMBER + timedelta(days=2), (*HENEX, PRICE, LOAD_FORECAST, TEMPERATURE)
    )
    run = _recorded_run(
        tmp_path / "run", NOVEMBER, 2, {"epf_naive": MARK, "yesterday": MARK, "lear": 101.0}
    )

    site = tmp_path / "site"
    run_export(conn, site, leaderboard_runs=[run])
    assert {n for n in _names(site) if n.startswith(("market", "model"))} == {
        "market-recent",
        "model-errors",
        "model-lear",
    }
    recent = _read(site, "market-recent")
    series = recent["series"]
    assert isinstance(series, dict)
    assert not [key for key in series if key.startswith("henex.")]
    assert any(value is not None for value in series[LOAD_FORECAST]["values"])
    assert "actual" not in _read(site, "model-lear")
    for path in site.iterdir():
        if path.stem not in ("model-errors", "leaderboard"):  # errors, which are large here
            assert max(_numbers(json.loads(path.read_text())), default=0) < MARK / 2, path.name

    run_export(conn, site, with_actuals=True, leaderboard_runs=[run])
    assert {"market-daily", "model-epf_naive", "model-yesterday"} <= _names(site)
    series = _read(site, "market-recent")["series"]
    assert isinstance(series, dict)
    assert max(v for v in series[PRICE]["values"] if v is not None) > MARK
    actual = _read(site, "model-lear")["actual"]
    assert isinstance(actual, list)
    assert min(actual) > MARK / 2


def test_without_the_flag_a_fallback_day_has_no_forecast(conn: Conn, tmp_path: Path) -> None:
    """A fallback forecast is the EPF naive one, a copy of the prices of an earlier day."""
    _constant_prices(conn, NOVEMBER, NOVEMBER + timedelta(days=2), 100.0)
    run = _recorded_run(tmp_path / "run", NOVEMBER, 2, {"epf_naive": MARK, "lear": 101.0})
    frame = pd.read_csv(run / "forecasts.csv")
    # lear falls back on the first day, and equals epf_naive in one quarter-hour of the second.
    first = frame["day"] == NOVEMBER.isoformat()
    frame.loc[first, "lear"] = MARK
    frame.loc[(~first).idxmax(), "lear"] = MARK
    frame.to_csv(run / "forecasts.csv", index=False)

    site = tmp_path / "site"
    run_export(conn, site, leaderboard_runs=[run])
    model = _read(site, "model-lear")
    count = int(first.sum())
    for column in ("p10", "p50", "p90"):
        values = model[column]
        assert isinstance(values, list)
        assert values[:count] == [None] * count
        assert None not in values[count:]

    run_export(conn, site, with_actuals=True, leaderboard_runs=[run])
    p50 = _read(site, "model-lear")["p50"]
    assert isinstance(p50, list)
    assert p50[:count] == [MARK] * count


def test_without_the_flag_a_run_without_epf_naive_is_refused(conn: Conn, tmp_path: Path) -> None:
    _constant_prices(conn, NOVEMBER, NOVEMBER + timedelta(days=1), 100.0)
    run = _recorded_run(tmp_path / "run", NOVEMBER, 1, {"epf_naive": 102.0})
    other = _recorded_run(tmp_path / "other", NOVEMBER, 1, {"lear": 101.0})
    site = tmp_path / "site"
    with pytest.raises(LeaderboardError, match="no epf_naive column"):
        run_export(conn, site, leaderboard_runs=[run, other])
    assert not site.exists()
    run_export(conn, site, with_actuals=True, leaderboard_runs=[run, other])
    assert "model-lear" in _names(site)


def test_files_with_prices_of_an_earlier_run_are_removed(conn: Conn, tmp_path: Path) -> None:
    _constant_prices(conn, NOVEMBER, NOVEMBER + timedelta(days=1), 100.0)
    run = _recorded_run(tmp_path / "run", NOVEMBER, 1, {"epf_naive": 102.0, "lear": 101.0})
    site = tmp_path / "site"
    run_export(conn, site, with_actuals=True, leaderboard_runs=[run])
    # Without the runs a flagged export leaves the model files.
    run_export(conn, site, with_actuals=True)
    assert {"market-daily", "model-epf_naive", "model-lear", "model-errors"} <= _names(site)

    run_export(conn, site)
    assert not {"market-daily", "model-epf_naive", "model-lear"} & _names(site)
    assert {"model-errors", "leaderboard", "market-recent"} <= _names(site)

    # A model file without prices stays when there are no runs, and goes when they lack it.
    run_export(conn, site, leaderboard_runs=[run])
    run_export(conn, site)
    assert "model-lear" in _names(site)
    other = _recorded_run(tmp_path / "other", NOVEMBER, 1, {"epf_naive": 103.0, "chronos": 99.0})
    run_export(conn, site, leaderboard_runs=[other])
    assert {n for n in _names(site) if n.startswith("model-")} == {"model-errors", "model-chronos"}


def test_a_model_name_that_is_no_file_name_is_refused(conn: Conn, tmp_path: Path) -> None:
    _constant_prices(conn, NOVEMBER, NOVEMBER + timedelta(days=1), 100.0)
    run = _recorded_run(tmp_path / "run", NOVEMBER, 1, {"../lear": 101.0})
    with pytest.raises(ExportError, match="no file can be named"):
        run_export(conn, tmp_path / "site", leaderboard_runs=[run])
    assert not (tmp_path / "site").exists()


@pytest.mark.parametrize(("day", "count"), [(SPRING, 92), (AUTUMN, 100)])
def test_the_clock_changes(conn: Conn, tmp_path: Path, day: date, count: int) -> None:
    store(conn, history(day, day + timedelta(days=1), only=(PRICE,)))
    rows = conn.execute("SELECT value FROM observation ORDER BY ts_utc").fetchall()
    prices = [float(row[0]) for row in rows]
    run_export(conn, tmp_path, with_actuals=True)

    recent = _read(tmp_path, "market-recent")
    series, ts = recent["series"], recent["ts"]
    assert isinstance(series, dict)
    assert isinstance(ts, list)
    last = series[PRICE]["values"][-count:]
    # Each hourly price is repeated over its four quarter-hours.
    assert last == pytest.approx([round(p, 2) for p in prices for _ in range(4)], abs=0.006)
    assert len(ts) == len(series[PRICE]["values"])
    assert series[PRICE]["values"][-count - 1] is None

    daily = _read(tmp_path, "market-daily")
    days, price, hours = daily["days"], daily["price"], daily["price_by_hour"]
    assert isinstance(days, list)
    assert isinstance(price, dict)
    assert isinstance(hours, list)
    assert (days[0], days[-1]) == ("2020-11-01", day.isoformat())
    assert price["mean"][0] is None
    assert price["non_positive"][0] is None
    assert price["open"][-1] == pytest.approx(prices[0], abs=0.006)
    assert price["close"][-1] == pytest.approx(prices[-1], abs=0.006)
    assert price["high"][-1] == pytest.approx(max(prices), abs=0.006)
    assert price["low"][-1] == pytest.approx(min(prices), abs=0.006)
    assert price["non_positive"][-1] == 0
    if day == SPRING:
        assert [h is None for h in hours[-1]] == [hour == 2 for hour in range(24)]
    else:
        assert hours[-1][2] == pytest.approx((prices[2] + prices[3]) / 2, abs=0.006)
        assert hours[-1][3] == pytest.approx(prices[4], abs=0.006)


def test_inputs_are_as_known_at_the_issue_time(conn: Conn, tmp_path: Path) -> None:
    store(conn, history(NOVEMBER, NOVEMBER + timedelta(days=1)))
    revised = issue_time(NOVEMBER) + timedelta(hours=1)
    store(conn, later_vintages(NOVEMBER, NOVEMBER + timedelta(days=1), revised, 5000.0))
    run_export(conn, tmp_path)
    series = _read(tmp_path, "market-recent")["series"]
    assert isinstance(series, dict)
    for series_id in (LOAD_FORECAST, TEMPERATURE):
        assert max(v for v in series[series_id]["values"] if v is not None) < 1000
    # The system series are not inputs as issued: the latest version is shown.
    reserve = series[admie.RESERVE_UP_SERIES]["values"]
    assert min(v for v in reserve if v is not None) >= 5000


def test_the_weather_does_not_decide_the_last_day(conn: Conn, tmp_path: Path) -> None:
    store(conn, history(NOVEMBER, NOVEMBER + timedelta(days=1), only=(LOAD_FORECAST,)))
    later = NOVEMBER + timedelta(days=3)
    store(conn, history(later, later + timedelta(days=1), only=(TEMPERATURE,)))
    run_export(conn, tmp_path)
    ts = _read(tmp_path, "market-recent")["ts"]
    assert isinstance(ts, list)
    assert ts[-1] == "2025-11-02T22:45:00Z"
    assert len(ts) == 60 * 96 + 4  # one of the 60 days has 100 quarter-hours


def test_every_series_has_the_unit_of_the_database(conn: Conn, tmp_path: Path) -> None:
    run_export(conn, tmp_path, with_actuals=True)
    units = {
        str(row[0]): str(row[1]) for row in conn.execute("SELECT id, unit FROM series").fetchall()
    }
    series = _read(tmp_path, "market-recent")["series"]
    assert isinstance(series, dict)
    assert {key: block["unit"] for key, block in series.items()} == {
        key: units[key] for key in series
    }
    weather = [key for key, block in series.items() if block["group"] == "weather"]
    assert sorted(weather) == sorted(openmeteo.SERIES_IDS)
    assert set(henex.SERIES_IDS) <= set(series)


def test_the_errors_by_hour_month_and_regime(conn: Conn, tmp_path: Path) -> None:
    first = date(2025, 11, 1)
    # A year of prices at 100 gives the spike threshold 100.
    _constant_prices(conn, first - timedelta(days=charts.HISTORY_DAYS), first, 100.0)
    for offset, price in enumerate((100.0, -10.0, 200.0)):
        day = first + timedelta(days=offset)
        _constant_prices(conn, day, day + timedelta(days=1), price)
    run = _recorded_run(tmp_path / "run", first, 3, {"epf_naive": 105.0, "lear": 104.0})
    run_export(conn, tmp_path / "site", leaderboard_runs=[run])
    found = _read(tmp_path / "site", "model-errors")
    assert found["window"] == {"start": "2025-11-01", "end": "2025-11-04", "days": 3}
    assert found["months"] == ["2025-11"]
    models = found["models"]
    assert isinstance(models, dict)
    lear = models["lear"]
    mean = round((4 + 114 + 96) / 3, 2)
    assert lear["mae_by_hour"] == [mean] * 24
    assert lear["mae_by_month"] == [mean]
    assert lear["mae_by_regime"] == [114, 4, 96]
    assert lear["coverage_by_hour"] == [33.3] * 24
    model = _read(tmp_path / "site", "model-lear")
    p50, ts = model["p50"], model["ts"]
    assert isinstance(p50, list)
    assert isinstance(ts, list)
    assert (p50[0], ts[0]) == (104, "2025-10-31T23:00:00Z")
