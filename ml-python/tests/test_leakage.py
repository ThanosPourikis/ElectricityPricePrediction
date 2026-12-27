"""Leakage: nothing published after the issue time may reach a feature or a forecast.

Each test stores a history, reads it, then rewrites the future and reads again.
"""

from collections.abc import Callable, Iterable
from datetime import date, datetime, timedelta
from functools import partial
from typing import Any, LiteralString

import pandas as pd
import psycopg
import pytest
from fake_chronos import FakePipeline
from fake_tabpfn import FakeRegressor
from history import INPUTS, LEAR_INPUTS, Row, history, snapshot, store, vintage
from sklearn.linear_model import LassoLarsIC

from epp.backtest import walk_forward
from epp.backtest.bands import BAND_DAYS
from epp.backtest.baselines import forecast_baselines
from epp.backtest.run import compute_forecasts
from epp.features import GROUPS, build_features
from epp.features_lear import COLUMNS, build_lear_inputs
from epp.ingest import admie, openmeteo
from epp.ingest.availability import available_at
from epp.ingest.henex import SERIES_ID as PRICE
from epp.models import SPECS, chronos, ddnn, ddnn_net, lear, tabpfn, trees
from epp.store.observations import read_known_at_issue, write_issued
from epp.timegrid import MARKET_TZ, Point, day_bounds, days_between, issue_time

pytestmark = pytest.mark.integration

Conn = psycopg.Connection[tuple[Any, ...]]

LOAD = "admie.load_forecast"
# A normal day, both clock changes, and the first day of 15 minute prices.
DAYS = [date(2025, 6, 11), date(2025, 3, 30), date(2025, 10, 26), date(2025, 10, 1)]


def _store_day(conn: Conn, series: str, day: date, issued: datetime, value: float) -> None:
    start, end = day_bounds(day, MARKET_TZ)
    hours = int((end - start) / timedelta(hours=1))
    points = [Point(start + timedelta(hours=h), value + h, 60) for h in range(hours)]
    write_issued(conn, series, points, issued, issued)


def _store_history(conn: Conn, day: date) -> None:
    """Prices at 14:20 and load versions at 09:20 and 13:20 Athens, each on the day before."""
    for offset, target in enumerate(days_between(day - timedelta(days=8), day + timedelta(days=2))):
        ten = issue_time(target)
        _store_day(conn, PRICE, target, ten + timedelta(hours=4, minutes=20), 100.0 * offset)
        _store_day(conn, LOAD, target, ten - timedelta(minutes=40), 1000.0 * offset)
        _store_day(conn, LOAD, target, ten + timedelta(hours=3, minutes=20), 1000.0 * offset + 500)


@pytest.mark.parametrize("day", DAYS, ids=str)
def test_values_published_after_the_issue_time_change_nothing(conn: Conn, day: date) -> None:
    _store_history(conn, day)
    before = read_known_at_issue(snapshot(conn), [PRICE, LOAD], [day], days_back=7)
    # Test only: the store itself never updates a row.
    changed = conn.execute(
        "UPDATE observation SET value = value * -7 - 13 WHERE available_at > %s", (issue_time(day),)
    ).rowcount
    assert changed > 0
    after = read_known_at_issue(snapshot(conn), [PRICE, LOAD], [day], days_back=7)
    pd.testing.assert_frame_equal(before, after)
    assert (after["available_at"] <= issue_time(day)).all()


@pytest.mark.parametrize("day", DAYS, ids=str)
def test_known_at_issue_holds_yesterdays_price_and_todays_first_load_version(
    conn: Conn, day: date
) -> None:
    _store_history(conn, day)
    frame = read_known_at_issue(snapshot(conn), [PRICE, LOAD], [day], days_back=7)
    start, end = day_bounds(day, MARKET_TZ)
    price, load = frame[frame["series_id"] == PRICE], frame[frame["series_id"] == LOAD]
    # All of D-1, also the hours after the issue time, and nothing of D.
    assert price["ts_utc"].max() == start - timedelta(hours=1)
    assert price["ts_utc"].min() == day_bounds(day - timedelta(days=7), MARKET_TZ)[0]
    own = load[load["ts_utc"] >= start]
    assert len(own) == (end - start) / timedelta(hours=1)
    assert own["value"].min() == 8000.0  # version 1, not the 13:20 version
    # Version 2 of D-1 came out on D-2, so it has replaced version 1.
    assert load.loc[load["ts_utc"] < start, "value"].max() >= 7500.0


def test_each_day_is_read_at_its_own_issue_time(conn: Conn) -> None:
    day = date(2025, 6, 11)
    _store_history(conn, day)
    days = [day - timedelta(days=1), day]
    together = read_known_at_issue(snapshot(conn), [PRICE, LOAD], days, days_back=2)
    alone = pd.concat(
        [read_known_at_issue(snapshot(conn), [PRICE, LOAD], [d], days_back=2) for d in days]
    )
    pd.testing.assert_frame_equal(together, alone.reset_index(drop=True))


def test_a_value_published_exactly_at_the_issue_time_is_known(conn: Conn) -> None:
    day = date(2025, 6, 11)
    _store_day(conn, LOAD, day, issue_time(day), 1.0)
    assert len(read_known_at_issue(snapshot(conn), [LOAD], [day])) == 24
    _store_day(conn, PRICE, day, issue_time(day) + timedelta(seconds=1), 1.0)
    assert read_known_at_issue(snapshot(conn), [PRICE], [day]).empty


@pytest.mark.parametrize("day", DAYS, ids=str)
def test_baselines_ignore_values_published_after_the_issue_time(conn: Conn, day: date) -> None:
    _store_history(conn, day)
    before = forecast_baselines(snapshot(conn), [day])
    assert before[["yesterday", "last_week", "epf_naive"]].notna().all().all()
    # Test only: the store itself never updates a row.
    changed = conn.execute(
        "UPDATE observation SET value = value * -7 - 13 WHERE available_at > %s", (issue_time(day),)
    ).rowcount
    assert changed > 0
    pd.testing.assert_frame_equal(before, forecast_baselines(snapshot(conn), [day]))


# The features and the Ridge forecast. A day needs 90 complete training days before the first
# block, which starts 56 days before it, so the history starts 160 days before the day.
HISTORY_DAYS = BAND_DAYS + 104
ALL_GROUPS = list(GROUPS)


def _store_known_at(
    conn: Conn,
    days: Iterable[date],
    series: Iterable[str],
    known: datetime,
    value: Callable[[str, int], float],
) -> None:
    """Store a vintage of ``series`` for ``days`` that is known from ``known``.

    ``value`` gets the series and the point number.
    """
    rows: list[Row] = []
    for target in days:
        for name in series:
            # Weather is known 7 hours after its run, so the run is 7 hours earlier.
            issued = known - (available_at(name, known) - known)
            rows.extend(vintage(name, target, issued, partial(value, name)))
    store(conn, iter(rows))


@pytest.mark.parametrize("day", DAYS, ids=str)
def test_later_vintages_change_no_feature_forecast_or_band(
    conn: Conn, monkeypatch: pytest.MonkeyPatch, day: date
) -> None:
    # Ridge, one variant of each tree library, Chronos-2, TabPFN-2 (with a fake pipeline and a
    # fake regressor that depend on all their inputs) and their average. To keep this quick the
    # trees get one block of the 57 days, and a search of at most 60 trees: the inputs and the
    # fits are real.
    models = ["ridge", "xgboost", "lightgbm", "chronos", "tabpfn", "average"]
    monkeypatch.setattr(chronos, "load_pipeline", FakePipeline)
    monkeypatch.setattr(tabpfn, "load_regressor", FakeRegressor)
    monkeypatch.setattr(walk_forward, "BLOCK_DAYS", BAND_DAYS + 14)
    monkeypatch.setattr(trees, "MAX_TREES", 60)
    store(conn, history(day - timedelta(days=HISTORY_DAYS), day + timedelta(days=3)))
    features_before = build_features(snapshot(conn), [day], ALL_GROUPS)
    forecast_before = compute_forecasts(snapshot(conn), day, day + timedelta(days=1), models).table
    assert features_before["available_at"].notna().all()
    assert (features_before["available_at"] <= issue_time(day)).all()
    bands = [f"{model}{suffix}" for model in models for suffix in ("", "_p10", "_p90")]
    assert forecast_before[bands].notna().all().all()
    # One minute and three days after the issue time, for the last 70 days up to two days after
    # the day: the prices of the day and later, and every other input.
    later = days_between(day - timedelta(days=70), day + timedelta(days=3))
    after_a_minute = issue_time(day) + timedelta(minutes=1)
    _store_known_at(conn, later, INPUTS, after_a_minute, lambda _s, i: 987_654.0 + i)
    after_days = issue_time(day) + timedelta(days=3)
    _store_known_at(conn, later, INPUTS, after_days, lambda _s, i: -987_654.0 - i)
    pd.testing.assert_frame_equal(
        features_before, build_features(snapshot(conn), [day], ALL_GROUPS)
    )
    forecast_after = compute_forecasts(snapshot(conn), day, day + timedelta(days=1), models).table
    pd.testing.assert_frame_equal(forecast_before, forecast_after)


def _changed(
    conn: Conn, day: date, where: LiteralString, params: tuple[Any, ...]
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Return the Chronos-2 forecast of ``day`` before and after a change of the rows ``where``.

    The change is rolled back. Only rows known at the issue time are shifted, except in the first
    case that the caller makes.
    """
    models = ["chronos"]
    before = compute_forecasts(snapshot(conn), day, day + timedelta(days=1), models).table
    with conn.transaction(force_rollback=True):
        changed = conn.execute(
            f"UPDATE observation SET value = value + 1000 WHERE {where}",  # noqa: S608
            params,
        ).rowcount
        assert changed > 0
        after = compute_forecasts(snapshot(conn), day, day + timedelta(days=1), models).table
    return before, after


@pytest.mark.parametrize("day", DAYS, ids=str)
def test_chronos_reads_the_prices_and_inputs_before_the_issue_time_and_nothing_later(
    conn: Conn, monkeypatch: pytest.MonkeyPatch, day: date
) -> None:
    # The fake pipeline depends on every price and covariate of the context and on the covariates
    # of the day, so a change that reaches the model changes the forecast.
    monkeypatch.setattr(chronos, "load_pipeline", FakePipeline)
    start = day - timedelta(days=BAND_DAYS + chronos.HISTORY_DAYS + 3)
    store(conn, history(start, day + timedelta(days=3), 0, LEAR_INPUTS))
    issue = issue_time(day)
    own = day_bounds(day, MARKET_TZ)
    before_day = day_bounds(day - timedelta(days=1), MARKET_TZ)
    month_ago = day_bounds(day - timedelta(days=30), MARKET_TZ)
    known = "series_id = %s AND ts_utc >= %s AND ts_utc < %s AND available_at <= %s"
    # Anything published after the issue time changes nothing.
    before, after = _changed(conn, day, "available_at > %s", (issue,))
    pd.testing.assert_frame_equal(before, after)
    # The day before (the latest price in the context), a price a month earlier, the load forecast
    # of the day (a known covariate) and the load forecast of a month earlier (a past covariate)
    # all change it.
    for series, bounds in (
        (PRICE, before_day),
        (PRICE, month_ago),
        (LOAD, own),
        (LOAD, month_ago),
    ):
        before, after = _changed(conn, day, known, (series, *bounds, issue))
        assert not before.equals(after), (series, bounds)


@pytest.mark.parametrize("day", DAYS, ids=str)
def test_a_value_published_exactly_at_the_issue_time_is_a_feature(conn: Conn, day: date) -> None:
    store(conn, history(day - timedelta(days=9), day + timedelta(days=2)))
    index = {series: 1000.0 + j for j, series in enumerate(INPUTS)}
    at_issue = issue_time(day)
    for series in INPUTS:
        refs = [day - timedelta(days=d) for d in range(1, 8)] if series == PRICE else [day]
        if series in GROUPS["henex"].series:
            refs = [day - timedelta(days=1)]
        # Series j is 1000 + j at exactly the issue time, and 5000 + j one second later.
        _store_known_at(conn, refs, [series], at_issue, lambda s, _i: index[s])
        later = at_issue + timedelta(seconds=1)
        _store_known_at(conn, refs, [series], later, lambda s, _i: index[s] + 4000.0)
    frame = build_features(snapshot(conn), [day], ALL_GROUPS)
    load, res = index[admie.LOAD_FORECAST_SERIES], index[admie.RES_FORECAST_SERIES]
    expected = {
        "price_d1": index[PRICE],
        "price_d7": index[PRICE],
        "price_mean_7d": index[PRICE],
        "load_forecast": load,
        "res_forecast": res,
        "net_load": load - res,
        **{
            s: index[s] for g in ("henex", "requirements", "availability") for s in GROUPS[g].series
        },
    }
    for variable in openmeteo.VARIABLES:
        cities = [index[openmeteo.series_id(c.name, variable)] for c in openmeteo.CITIES]
        expected[variable] = sum(cities) / len(cities)
    for column, value in expected.items():
        assert frame[column].to_numpy() == pytest.approx(value), column
    assert (frame["available_at"] == pd.Timestamp(at_issue)).all()


# LEAR needs more complete training days than it has inputs, so the history is much longer. To
# keep this test quick, only what does not matter for leakage is cut down: the minimum number of
# training days (as small as the 247 inputs allow) and the window of the variant, the blocks (one
# block holds the 57 days), and the path of the penalty search (10 steps). The inputs, the
# transforms and the fits are real.
LEAR_TEST_MIN_DAYS = 250
LEAR_HISTORY_DAYS = BAND_DAYS + LEAR_TEST_MIN_DAYS + 12
# Two of the days only, to keep the suite quick: the autumn clock change and a normal day.
LEAR_DAYS = [date(2025, 10, 26), date(2025, 6, 11)]


@pytest.mark.parametrize("day", LEAR_DAYS, ids=str)
def test_later_vintages_change_no_lear_input_forecast_or_band(
    conn: Conn, monkeypatch: pytest.MonkeyPatch, day: date
) -> None:
    monkeypatch.setattr(lear, "MIN_TRAIN_DAYS", LEAR_TEST_MIN_DAYS)
    monkeypatch.setattr(walk_forward, "BLOCK_DAYS", BAND_DAYS + 14)
    monkeypatch.setattr(lear, "LassoLarsIC", partial(LassoLarsIC, max_iter=10))
    monkeypatch.setitem(SPECS, "lear_short", lear.LearSpec(LEAR_TEST_MIN_DAYS + 6))
    # The DDNN has the inputs of LEAR: two members and a few epochs, the rest is real.
    monkeypatch.setattr(ddnn, "MIN_TRAIN_DAYS", LEAR_TEST_MIN_DAYS)
    monkeypatch.setattr(ddnn, "MEMBERS", 2)
    monkeypatch.setattr(ddnn_net, "MAX_EPOCHS", 10)
    monkeypatch.setitem(SPECS, "ddnn", ddnn.DdnnSpec(LEAR_TEST_MIN_DAYS + 6))
    models = ["lear_short", "ddnn"]
    first = day - timedelta(days=LEAR_HISTORY_DAYS)
    store(conn, history(first, day + timedelta(days=3), 0, LEAR_INPUTS))
    inputs_before = build_lear_inputs(snapshot(conn), [day])
    forecast_before = compute_forecasts(snapshot(conn), day, day + timedelta(days=1), models).table
    assert not inputs_before[list(COLUMNS)].isna().any().any()
    assert inputs_before["available_at"].notna().all()
    assert (inputs_before["available_at"] <= issue_time(day)).all()
    bands = [f"{model}{suffix}" for model in models for suffix in ("", "_p10", "_p90")]
    assert forecast_before[bands].notna().all().all()
    # One minute and three days after the issue time, for the last 70 days up to two days after
    # the day: every version of the price, load and RES forecasts that came out too late, D-1 and
    # D-7 included.
    later = days_between(day - timedelta(days=70), day + timedelta(days=3))
    after_a_minute = issue_time(day) + timedelta(minutes=1)
    _store_known_at(conn, later, LEAR_INPUTS, after_a_minute, lambda _s, i: 987_654.0 + i)
    after_days = issue_time(day) + timedelta(days=3)
    _store_known_at(conn, later, LEAR_INPUTS, after_days, lambda _s, i: -987_654.0 - i)
    pd.testing.assert_frame_equal(inputs_before, build_lear_inputs(snapshot(conn), [day]))
    forecast_after = compute_forecasts(snapshot(conn), day, day + timedelta(days=1), models).table
    pd.testing.assert_frame_equal(forecast_before, forecast_after)
