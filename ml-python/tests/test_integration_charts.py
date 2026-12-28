"""Integration tests of the chart files of the website export. All values are made up."""

import json
from collections.abc import Iterator, Sequence
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd
import pytest
from history import HENEX, PRICE, Row, history, later_vintages, store

from epp.backtest.leaderboard import LeaderboardError
from epp.ingest import admie, henex, openmeteo
from epp.ingest.availability import available_at
from epp.jobs import charts
from epp.jobs.export import ExportError, run_export
from epp.slots import intervals
from epp.store.observations import Connection as Conn
from epp.timegrid import MARKET_TZ, day_bounds, issue_time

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
        "market-months",
        "market-2025-11",
        "models-index",
        "model-errors",
        "model-lear-2025",
    }
    recent = _read(site, "market-recent")
    series = recent["series"]
    assert isinstance(series, dict)
    assert not [key for key in series if key.startswith("henex.")]
    assert any(value is not None for value in series[LOAD_FORECAST]["values"])
    assert "actual" not in _read(site, "model-lear-2025")
    month = _read(site, "market-2025-11")["series"]
    assert isinstance(month, dict)
    assert not [key for key in month if key.startswith("henex.")]
    for path in site.iterdir():
        if path.stem not in ("model-errors", "leaderboard"):  # errors, which are large here
            assert max(_numbers(json.loads(path.read_text())), default=0) < MARK / 2, path.name

    run_export(conn, site, with_actuals=True, leaderboard_runs=[run])
    assert {"market-daily", "model-epf_naive-2025", "model-yesterday-2025"} <= _names(site)
    series = _read(site, "market-recent")["series"]
    assert isinstance(series, dict)
    assert max(v for v in series[PRICE]["values"] if v is not None) > MARK
    month = _read(site, "market-2025-11")["series"]
    assert isinstance(month, dict)
    assert max(v for v in month[PRICE]["values"] if v is not None) > MARK
    actual = _read(site, "model-lear-2025")["actual"]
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
    model = _read(site, "model-lear-2025")
    count = int(first.sum())
    for column in ("p10", "p50", "p90"):
        values = model[column]
        assert isinstance(values, list)
        assert values[:count] == [None] * count
        assert None not in values[count:]

    run_export(conn, site, with_actuals=True, leaderboard_runs=[run])
    p50 = _read(site, "model-lear-2025")["p50"]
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
    assert "model-lear-2025" in _names(site)


def test_files_with_prices_of_an_earlier_run_are_removed(conn: Conn, tmp_path: Path) -> None:
    _constant_prices(conn, NOVEMBER, NOVEMBER + timedelta(days=1), 100.0)
    run = _recorded_run(tmp_path / "run", NOVEMBER, 1, {"epf_naive": 102.0, "lear": 101.0})
    site = tmp_path / "site"
    run_export(conn, site, with_actuals=True, leaderboard_runs=[run])
    # A file of the older layout goes in any case.
    (site / "model-lear.json").write_text("{}")
    # Without the runs a flagged export leaves the model files.
    run_export(conn, site, with_actuals=True)
    flagged = {"market-daily", "market-2025-11", "model-epf_naive-2025", "model-lear-2025"}
    assert flagged | {"model-errors", "models-index"} <= _names(site)
    assert "model-lear" not in _names(site)

    run_export(conn, site)
    # There is no series but the price, so no month is left.
    assert not (flagged | {"models-index"}) & _names(site)
    assert {"model-errors", "leaderboard", "market-recent", "market-months"} <= _names(site)

    # A model file without prices stays when there are no runs, and goes when they lack it.
    run_export(conn, site, leaderboard_runs=[run])
    run_export(conn, site)
    assert {"model-lear-2025", "models-index"} <= _names(site)
    other = _recorded_run(tmp_path / "other", NOVEMBER, 1, {"epf_naive": 103.0, "chronos": 99.0})
    run_export(conn, site, leaderboard_runs=[other])
    assert {n for n in _names(site) if n.startswith("model-")} == {
        "model-errors",
        "model-chronos-2025",
    }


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
    model = _read(tmp_path / "site", "model-lear-2025")
    p50 = model["p50"]
    assert isinstance(p50, list)
    assert (p50[0], model["start"], model["step_minutes"]) == (104, "2025-10-31T23:00:00Z", 15)


def _months(directory: Path) -> list[str]:
    months = _read(directory, "market-months")["months"]
    assert isinstance(months, list)
    return [str(month) for month in months]


def _stamp(directory: Path, name: str) -> object:
    """Return when the file was generated, which changes only when it is written again."""
    return _read(directory, name)["generated_at"]


def _series_of(directory: Path, name: str) -> dict[str, dict[str, object]]:
    series = _read(directory, name)["series"]
    assert isinstance(series, dict)
    return {str(key): dict[str, object](block) for key, block in series.items()}


def _ts(directory: Path, name: str) -> list[object]:
    ts = _read(directory, name)["ts"]
    assert isinstance(ts, list)
    return list[object](ts)


def test_only_months_that_can_change_are_written_again(conn: Conn, tmp_path: Path) -> None:
    old = date(2025, 9, 30)
    store(conn, history(old, old + timedelta(days=2), only=(LOAD_FORECAST,)))
    today = datetime.now(MARKET_TZ).date()
    store(conn, history(today, today + timedelta(days=1), only=(LOAD_FORECAST,)))
    run_export(conn, tmp_path)
    months = _months(tmp_path)
    assert months[:3] == ["2025-09", "2025-10", "2025-11"]
    assert months[-1] == f"{today:%Y-%m}"
    assert {f"market-{month}" for month in months} <= _names(tmp_path)
    first = _stamp(tmp_path, "market-2025-09")
    assert len(_ts(tmp_path, "market-2025-09")) == 30 * 96
    current = _stamp(tmp_path, f"market-{today:%Y-%m}")

    (tmp_path / "market-2019-01.json").write_text("{}")
    short = _read(tmp_path, "market-2025-10")
    short["ts"] = _ts(tmp_path, "market-2025-10")[:96]
    (tmp_path / "market-2025-10.json").write_text(json.dumps(short))
    run_export(conn, tmp_path)
    assert "market-2019-01" not in _names(tmp_path)
    assert _stamp(tmp_path, "market-2025-09") == first
    assert len(_ts(tmp_path, "market-2025-10")) == 31 * 96 + 4
    assert _stamp(tmp_path, f"market-{today:%Y-%m}") != current

    run_export(conn, tmp_path, all_months=True)
    assert _stamp(tmp_path, "market-2025-09") != first


def test_a_month_kept_from_a_flagged_export_loses_its_prices(conn: Conn, tmp_path: Path) -> None:
    _store_marked(conn, NOVEMBER, NOVEMBER + timedelta(days=1), (PRICE, *HENEX, LOAD_FORECAST))
    run_export(conn, tmp_path, with_actuals=True)
    assert PRICE in _series_of(tmp_path, "market-2025-11")

    run_export(conn, tmp_path)
    assert not [k for k in _series_of(tmp_path, "market-2025-11") if k.startswith("henex.")]
    for path in tmp_path.glob("market*.json"):
        assert max(_numbers(json.loads(path.read_text())), default=0) < MARK / 2, path.name

    # And back: the month gets its prices again.
    run_export(conn, tmp_path, with_actuals=True)
    assert PRICE in _series_of(tmp_path, "market-2025-11")


def test_the_availability_is_in_the_market_files(conn: Conn, tmp_path: Path) -> None:
    store(conn, history(NOVEMBER, NOVEMBER + timedelta(days=1), only=(admie.GAS_SERIES,)))
    value = conn.execute("SELECT value FROM observation").fetchone()
    assert value is not None
    run_export(conn, tmp_path)
    for name in ("market-recent", "market-2025-11"):
        gas = _series_of(tmp_path, name)[admie.GAS_SERIES]
        assert (gas["group"], gas["unit"]) == ("availability", "MW")
        values = gas["values"]
        assert isinstance(values, list)
        # One value per day, repeated over its quarter-hours.
        assert [v for v in values if v is not None] == [pytest.approx(value[0], abs=0.06)] * 96


LONG = date(2025, 12, 31)


def _history_and_leaderboard(conn: Conn, tmp_path: Path) -> tuple[Path, Path]:
    """Return a history run of two days, one per year, and a leaderboard run of the second."""
    _constant_prices(conn, LONG, LONG + timedelta(days=2), 100.0)
    long = _recorded_run(
        tmp_path / "long", LONG, 2, {"epf_naive": 104.0, "lear": 101.0, "ddnn": 102.0}
    )
    short = _recorded_run(
        tmp_path / "short",
        LONG + timedelta(days=1),
        1,
        {"epf_naive": 104.0, "lear": 99.0, "chronos": 98.0},
    )
    return long, short


def test_the_model_files_by_year(conn: Conn, tmp_path: Path) -> None:
    long, short = _history_and_leaderboard(conn, tmp_path)
    site = tmp_path / "site"
    run_export(conn, site, with_actuals=True, leaderboard_runs=[short], history_runs=[long])
    found = {n for n in _names(site) if n.startswith("model-")} - {"model-errors"}
    assert found == {
        "model-chronos-2026",
        "model-ddnn-2025",
        "model-ddnn-2026",
        "model-epf_naive-2025",
        "model-epf_naive-2026",
        "model-lear-2025",
        "model-lear-2026",
    }
    old, new = _read(site, "model-lear-2025"), _read(site, "model-lear-2026")
    assert (old["run"], old["start"], old["year"]) == (
        {"name": "long", "data_cutoff": "2099-01-01T00:00:00Z"},
        "2025-12-30T23:00:00Z",
        2025,
    )
    # The year of the leaderboard run comes from it, so it matches the scores.
    assert new["run"] == {"name": "short", "data_cutoff": "2099-01-01T00:00:00Z"}
    assert new["p50"] == [99] * 96
    assert new["actual"] == [100] * 96
    models = _read(site, "models-index")["models"]
    assert isinstance(models, dict)
    assert models["lear"] == {
        "first_day": "2025-12-31",
        "last_day": "2026-01-01",
        "years": [2025, 2026],
        "missing_days": [],
        "unseen_from": None,
    }
    assert models["chronos"]["unseen_from"] == "2025-11-01"
    assert models["chronos"]["first_day"] == "2026-01-01"


def test_a_year_of_a_model_has_gaps_as_nulls(conn: Conn, tmp_path: Path) -> None:
    _constant_prices(conn, NOVEMBER, NOVEMBER + timedelta(days=3), 100.0)
    run = _recorded_run(tmp_path / "run", NOVEMBER, 3, {"epf_naive": 104.0, "lear": 101.0})
    frame = pd.read_csv(run / "forecasts.csv")
    second = (NOVEMBER + timedelta(days=1)).isoformat()
    frame[frame["day"] != second].to_csv(run / "forecasts.csv", index=False)
    site = tmp_path / "site"
    run_export(conn, site, with_actuals=True, leaderboard_runs=[run])
    model = _read(site, "model-lear-2025")
    assert model["p50"] == [101] * 96 + [None] * 96 + [101] * 96
    # The price of a day without a forecast is there all the same.
    assert model["actual"] == [100] * 288
    models = _read(site, "models-index")["models"]
    assert isinstance(models, dict)
    assert models["lear"]["missing_days"] == [second]


def test_without_the_flag_the_years_hold_no_prices(conn: Conn, tmp_path: Path) -> None:
    long, short = _history_and_leaderboard(conn, tmp_path)
    frame = pd.read_csv(long / "forecasts.csv")
    frame.loc[frame["day"] == LONG.isoformat(), "ddnn"] = 104.0  # the fallback
    frame.to_csv(long / "forecasts.csv", index=False)
    site = tmp_path / "site"
    run_export(conn, site, leaderboard_runs=[short], history_runs=[long])
    assert not {n for n in _names(site) if "epf_naive" in n}
    for path in site.glob("model-*-*.json"):
        assert "actual" not in _read(site, path.stem)
    old = _read(site, "model-ddnn-2025")
    assert [old[key] for key in ("p10", "p50", "p90")] == [[None] * 96] * 3
    models = _read(site, "models-index")["models"]
    assert isinstance(models, dict)
    assert "epf_naive" not in models
    assert models["ddnn"]["missing_days"] == [LONG.isoformat()]


def test_runs_that_do_not_settle_the_model_files_are_refused(conn: Conn, tmp_path: Path) -> None:
    long, short = _history_and_leaderboard(conn, tmp_path)
    site = tmp_path / "site"
    with pytest.raises(ExportError, match="need the leaderboard runs"):
        run_export(conn, site, history_runs=[long])
    before = LONG - timedelta(days=1)
    other = _recorded_run(tmp_path / "other", before, 2, {"epf_naive": 104.0, "lear": 101.0})
    with pytest.raises(LeaderboardError, match="pass one of them"):
        run_export(conn, site, leaderboard_runs=[short], history_runs=[long, other])
    different = _recorded_run(tmp_path / "different", LONG, 2, {"lear": 90.0})
    with pytest.raises(LeaderboardError, match="differs between"):
        run_export(conn, site, leaderboard_runs=[short], history_runs=[long, different])
    # The leaderboard run lacks a day of its year that the history run has.
    wide = _recorded_run(
        tmp_path / "wide", LONG + timedelta(days=1), 2, {"epf_naive": 104.0, "lear": 99.0}
    )
    with pytest.raises(LeaderboardError, match="that the leaderboard run"):
        run_export(conn, site, leaderboard_runs=[short], history_runs=[wide])
    assert not site.exists()


def test_the_leaderboard_has_rmse_and_r2(conn: Conn, tmp_path: Path) -> None:
    for offset, price in enumerate((90.0, 110.0)):
        day = NOVEMBER + timedelta(days=offset)
        _constant_prices(conn, day, day + timedelta(days=1), price)
    run = _recorded_run(tmp_path / "run", NOVEMBER, 2, {"epf_naive": 100.0, "lear": 93.0})
    run_export(conn, tmp_path / "site", leaderboard_runs=[run])
    rows = _read(tmp_path / "site", "leaderboard")["rows"]
    assert isinstance(rows, list)
    found = {row["model"]: (row["rmse"], row["r2"]) for row in rows}
    assert found["epf_naive"] == (pytest.approx(10), pytest.approx(0))
    # Errors of 3 and 17 against a variance of 100.
    assert found["lear"] == (pytest.approx(149**0.5), pytest.approx(-0.49))


def _plant_rows(
    unit: str, day: date, value: float, *, issued: datetime | None = None
) -> Iterator[Row]:
    """Yield the daily value of ``unit`` for ``day``, published before the issue time."""
    start, end = day_bounds(day, MARKET_TZ)
    series = admie.unit_series_id(unit)
    issued = issued or issue_time(day) - timedelta(minutes=20)
    minutes = int((end - start) / timedelta(minutes=1))
    yield (series, start, available_at(series, issued), value, minutes, issued, issued)


def _plants(directory: Path) -> tuple[list[object], dict[str, object]]:
    found = _read(directory, "plants")
    days, plants = found["days"], found["plants"]
    assert isinstance(days, list)
    assert isinstance(plants, dict)
    return list[object](days), {str(key): plant for key, plant in plants.items()}


@pytest.mark.parametrize("day", [SPRING, AUTUMN])
def test_the_plants_have_one_value_per_day(conn: Conn, tmp_path: Path, day: date) -> None:
    before, after = day - timedelta(days=1), day + timedelta(days=2)
    late = issue_time(day) + timedelta(hours=1)
    store(
        conn,
        iter(
            [
                *_plant_rows("AG_DIMITRIOS5", before, 300.04),
                *_plant_rows("AG_DIMITRIOS5", day, 0.0),
                *_plant_rows("AG_DIMITRIOS5", after, 342.0),
                # Published after the issue time of the day: not known then.
                *_plant_rows("AG_DIMITRIOS5", day, 999.0, issued=late),
                *_plant_rows("KREMASTA", day, 437.2),
            ]
        ),
    )
    run_export(conn, tmp_path)
    days, plants = _plants(tmp_path)
    assert days == [(before + timedelta(days=n)).isoformat() for n in range(4)]
    assert plants == {
        "ag_dimitrios5": {
            "label": "AG_DIMITRIOS5",
            "fuel": "lignite",
            "max": 342,
            "values": [300, 0, None, 342],
        },
        "kremasta": {
            "label": "KREMASTA",
            "fuel": "hydro",
            "max": 437.2,
            "values": [None, 437.2, None, None],
        },
    }


def test_the_plants_are_the_same_without_the_flag_and_hold_no_henex_value(
    conn: Conn, tmp_path: Path
) -> None:
    _store_marked(conn, NOVEMBER, NOVEMBER + timedelta(days=1), (PRICE, *HENEX))
    store(conn, iter(list(_plant_rows("HERON1", NOVEMBER, 150.0))))
    run_export(conn, tmp_path / "without")
    run_export(conn, tmp_path / "with", with_actuals=True)
    without = _read(tmp_path / "without", "plants")
    assert max(_numbers(without)) < MARK / 2
    for key in ("days", "plants"):
        assert _read(tmp_path / "with", "plants")[key] == without[key]
    assert without["plants"] == {
        "heron1": {"label": "HERON1", "fuel": "gas", "max": 150, "values": [150]}
    }


def test_no_plant_value_gives_an_empty_document(conn: Conn, tmp_path: Path) -> None:
    run_export(conn, tmp_path)
    assert _plants(tmp_path) == ([], {})
