"""Leakage: nothing published after the issue time may reach a feature or a forecast.

Each test stores a history, reads it, then rewrites the future and reads again.
"""

from datetime import date, datetime, timedelta
from typing import Any

import pandas as pd
import psycopg
import pytest

from epp.backtest.baselines import forecast_baselines
from epp.ingest.henex import SERIES_ID as PRICE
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
    before = read_known_at_issue(conn, [PRICE, LOAD], [day], days_back=7)
    # Test only: the store itself never updates a row.
    changed = conn.execute(
        "UPDATE observation SET value = value * -7 - 13 WHERE available_at > %s", (issue_time(day),)
    ).rowcount
    assert changed > 0
    after = read_known_at_issue(conn, [PRICE, LOAD], [day], days_back=7)
    pd.testing.assert_frame_equal(before, after)
    assert (after["available_at"] <= issue_time(day)).all()


@pytest.mark.parametrize("day", DAYS, ids=str)
def test_known_at_issue_holds_yesterdays_price_and_todays_first_load_version(
    conn: Conn, day: date
) -> None:
    _store_history(conn, day)
    frame = read_known_at_issue(conn, [PRICE, LOAD], [day], days_back=7)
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
    together = read_known_at_issue(conn, [PRICE, LOAD], days, days_back=2)
    alone = pd.concat([read_known_at_issue(conn, [PRICE, LOAD], [d], days_back=2) for d in days])
    pd.testing.assert_frame_equal(together, alone.reset_index(drop=True))


def test_a_value_published_exactly_at_the_issue_time_is_known(conn: Conn) -> None:
    day = date(2025, 6, 11)
    _store_day(conn, LOAD, day, issue_time(day), 1.0)
    assert len(read_known_at_issue(conn, [LOAD], [day])) == 24
    _store_day(conn, PRICE, day, issue_time(day) + timedelta(seconds=1), 1.0)
    assert read_known_at_issue(conn, [PRICE], [day]).empty


@pytest.mark.parametrize("day", DAYS, ids=str)
def test_baselines_ignore_values_published_after_the_issue_time(conn: Conn, day: date) -> None:
    _store_history(conn, day)
    before = forecast_baselines(conn, [day])
    assert before[["yesterday", "last_week", "epf_naive"]].notna().all().all()
    # Test only: the store itself never updates a row.
    changed = conn.execute(
        "UPDATE observation SET value = value * -7 - 13 WHERE available_at > %s", (issue_time(day),)
    ).rowcount
    assert changed > 0
    pd.testing.assert_frame_equal(before, forecast_baselines(conn, [day]))
