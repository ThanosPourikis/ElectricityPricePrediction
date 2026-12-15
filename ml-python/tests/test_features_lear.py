"""Every LEAR input block by hand: a normal day, both clock changes, the first 15 minute day."""

from datetime import UTC, date, datetime, timedelta
from typing import cast

import numpy as np
import pandas as pd
import pytest
from fake_store import FakeSeries, fake_read, fold, local_hour

from epp import features_lear
from epp.features import PRICE
from epp.features_lear import COLUMNS, build_lear_inputs
from epp.ingest import admie
from epp.store.observations import Connection, Snapshot
from epp.timegrid import issue_time

CONN = Snapshot(cast("Connection", None), datetime(2100, 1, 1, tzinfo=UTC))
MTU = date(2025, 10, 1)
NORMAL, SPRING, AUTUMN = date(2025, 6, 11), date(2025, 3, 30), date(2025, 10, 26)
AFTER_SPRING, AFTER_AUTUMN = date(2025, 3, 31), date(2025, 10, 27)
DAYS = [NORMAL, SPRING, AUTUMN, MTU, AFTER_SPRING, AFTER_AUTUMN]
LOAD, RES = admie.LOAD_FORECAST_SERIES, admie.RES_FORECAST_SERIES
LOAD_ISP, RES_ISP = admie.LOAD_ISP_SERIES, admie.RES_ISP_SERIES
HOURS = np.arange(24.0)


def _at(day: date, delta: timedelta) -> datetime:
    return issue_time(day) + delta


def _price() -> FakeSeries:
    """Hourly before 2025-10-01 and 15 minutes after: 10 per day from NORMAL + hour.

    A repeated hour adds 100. The file of day R is out at 14:20 Athens on R-1.
    """
    return FakeSeries(
        resolution=lambda r: 15 if r >= MTU else 60,
        value=lambda r, ts, _i: 10.0 * (r - NORMAL).days + local_hour(ts) + 100.0 * fold(ts),
        published=lambda r: _at(r, timedelta(hours=4, minutes=20)),
    )


def _own(
    base: float, lead: timedelta, missing: tuple[date, ...] = (), skip_point: int | None = None
) -> FakeSeries:
    """A forecast: ``base`` + the number of the point in its day, out ``lead`` after the issue time.

    A day in ``missing`` has no value, and ``skip_point`` is a point that every day lacks.
    """
    return FakeSeries(
        resolution=lambda r: 15 if r >= MTU else 60,
        value=lambda r, _ts, i: None if r in missing or i == skip_point else base + i,
        published=lambda r: _at(r, lead),
    )


def _sources() -> dict[str, FakeSeries]:
    return {
        PRICE: _price(),
        LOAD: _own(1000.0, timedelta(minutes=-40)),
        RES: _own(300.0, timedelta(minutes=-30)),
    }


def _price_hours(reference: date) -> np.ndarray:
    """The 24 hourly means of the price of a reference day, by hand.

    The value is 10 per day from NORMAL + the hour. On the spring day the hour 2 does not exist and
    its 4 slots lie on a line from hour 1 to hour 3, which averages 2. On the autumn day the hour 2
    is 2 and 102, which averages 52.
    """
    hours = 10.0 * (reference - NORMAL).days + HOURS
    if reference == AUTUMN:
        hours[2] += 50.0
    return hours


def _own_hours(reference: date, base: float) -> np.ndarray:
    """The 24 hourly means of a forecast of ``base`` + the point number, by hand."""
    if reference == AUTUMN:
        # 15 minutes, 100 points. Slots 8 to 11 average the points i and i + 4, so 10 to 13.
        hours = base + 4 * HOURS + 1.5
        hours[2] = base + 11.5
        hours[3:] = base + 4 * HOURS[3:] + 5.5
        return hours
    if reference >= MTU:
        return base + 4 * HOURS + 1.5
    # Hourly. Spring: 23 points, hour 2 is the line from hour 1 to hour 3, which averages 1.5.
    hours = base + HOURS
    if reference == SPRING:
        hours[2] = base + 1.5
        hours[3:] = base + HOURS[3:] - 1
    return hours


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(features_lear, "read_known_at_issue", fake_read(_sources()))


def _block(row: pd.Series, name: str, lag: int) -> np.ndarray:
    return row[[f"{name}_d{lag}_h{hour:02d}" for hour in range(24)]].to_numpy(dtype=float)


def _row(day: date) -> pd.Series:
    frame = build_lear_inputs(CONN, [day])
    assert len(frame) == 1
    return frame.iloc[0]


def test_the_columns_are_247_inputs_in_the_order_of_the_model() -> None:
    assert len(COLUMNS) == 4 * 24 + 3 * 24 + 3 * 24 + 7 == 247
    assert len(set(COLUMNS)) == len(COLUMNS)
    assert COLUMNS[0] == "price_d1_h00"
    assert COLUMNS[24] == "price_d2_h00"
    assert COLUMNS[96] == "load_d0_h00"
    assert COLUMNS[96 + 24] == "load_d1_h00"
    assert COLUMNS[168] == "res_d0_h00"
    assert COLUMNS[-7:] == tuple(f"dow_{n}" for n in range(7))


@pytest.mark.usefixtures("store")
@pytest.mark.parametrize("day", DAYS, ids=str)
def test_the_price_blocks_by_hand(day: date) -> None:
    row = _row(day)
    for lag in (1, 2, 3, 7):
        np.testing.assert_allclose(_block(row, "price", lag), _price_hours(day - timedelta(lag)))


@pytest.mark.usefixtures("store")
@pytest.mark.parametrize("day", DAYS, ids=str)
def test_the_load_and_res_blocks_by_hand(day: date) -> None:
    row = _row(day)
    for lag in (0, 1, 7):
        reference = day - timedelta(days=lag)
        np.testing.assert_allclose(_block(row, "load", lag), _own_hours(reference, 1000.0))
        np.testing.assert_allclose(_block(row, "res", lag), _own_hours(reference, 300.0))


@pytest.mark.usefixtures("store")
def test_the_blocks_of_a_normal_day_in_plain_numbers() -> None:
    row = _row(NORMAL)
    # Hour 12: the price of D-1, D-2, D-3 and D-7, and the forecasts of D, D-1 and D-7.
    assert [row[f"price_d{lag}_h12"] for lag in (1, 2, 3, 7)] == [2.0, -8.0, -18.0, -58.0]
    assert [row[f"load_d{lag}_h12"] for lag in (0, 1, 7)] == [1012.0, 1012.0, 1012.0]
    assert [row[f"res_d{lag}_h00"] for lag in (0, 1, 7)] == [300.0, 300.0, 300.0]


@pytest.mark.usefixtures("store")
@pytest.mark.parametrize("day", DAYS, ids=str)
def test_the_weekday_dummies_and_the_latest_input_used(day: date) -> None:
    row = _row(day)
    for n in range(7):
        assert row[f"dow_{n}"] == float(day.weekday() == n)
    # The RES forecast of the day itself, 30 minutes before the issue time, is the latest.
    assert row["available_at"] == pd.Timestamp(issue_time(day) - timedelta(minutes=30))


@pytest.mark.usefixtures("store")
def test_one_row_per_day_in_the_order_asked() -> None:
    frame = build_lear_inputs(CONN, [AUTUMN, NORMAL])
    assert list(frame.columns) == ["day", "available_at", *COLUMNS]
    assert frame["day"].tolist() == [AUTUMN, NORMAL]
    assert not frame[list(COLUMNS)].isna().any().any()


def test_a_missing_input_makes_only_its_block_nan(monkeypatch: pytest.MonkeyPatch) -> None:
    sources = _sources()
    # The RES forecast lacks the point 5 of every day: a day that is not complete is all NaN.
    sources[RES] = _own(300.0, timedelta(minutes=-30), skip_point=5)
    monkeypatch.setattr(features_lear, "read_known_at_issue", fake_read(sources))
    row = _row(NORMAL)
    for lag in (0, 1, 7):
        assert np.isnan(_block(row, "res", lag)).all()
    assert not np.isnan(row[[*COLUMNS[:168], *COLUMNS[-7:]]].to_numpy(dtype=float)).any()


def test_a_price_that_is_not_known_yet_is_nan_for_that_lag_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sources = _sources()
    late = sources[PRICE]
    # The price of D-2 comes out after the issue time of D (a day late), the others on time.
    sources[PRICE] = FakeSeries(
        late.resolution,
        late.value,
        lambda r: (
            late.published(r)
            + (timedelta(days=3) if r == NORMAL - timedelta(days=2) else timedelta(0))
        ),
    )
    monkeypatch.setattr(features_lear, "read_known_at_issue", fake_read(sources))
    row = _row(NORMAL)
    assert np.isnan(_block(row, "price", 2)).all()
    for lag in (1, 3, 7):
        assert not np.isnan(_block(row, "price", lag)).any()


@pytest.mark.parametrize(
    ("file", "load", "res"),
    [(False, 5000.0, 4000.0), (True, 1000.0, 300.0)],
    ids=["isp-only", "file-and-isp"],
)
def test_the_isp_copy_is_used_only_for_a_day_without_a_forecast_file(
    monkeypatch: pytest.MonkeyPatch, file: bool, load: float, res: float
) -> None:
    sources = {
        PRICE: _price(),
        LOAD_ISP: _own(5000.0, timedelta(minutes=-20)),
        RES_ISP: _own(4000.0, timedelta(minutes=-10)),
    }
    # With the file, the day before has none: its blocks come from the copy, the others from it.
    no_file = (NORMAL - timedelta(days=1),)
    if file:
        sources[LOAD] = _own(1000.0, timedelta(minutes=-40), missing=no_file)
        sources[RES] = _own(300.0, timedelta(minutes=-30), missing=no_file)
    monkeypatch.setattr(features_lear, "read_known_at_issue", fake_read(sources))
    row = _row(NORMAL)
    for lag in (0, 7):
        np.testing.assert_allclose(_block(row, "load", lag), _own_hours(NORMAL, load))
        np.testing.assert_allclose(_block(row, "res", lag), _own_hours(NORMAL, res))
    # D-1 has no file in the second case, so it is the copy there, and in the first too.
    np.testing.assert_allclose(_block(row, "load", 1), _own_hours(NORMAL, 5000.0))
    np.testing.assert_allclose(_block(row, "res", 1), _own_hours(NORMAL, 4000.0))
    # The ISP rows of a day that uses its file do not count for ``available_at``.
    expected = timedelta(minutes=-10) if not file else timedelta(minutes=-30)
    assert row["available_at"] == pd.Timestamp(issue_time(NORMAL) + expected)


def test_nothing_known_gives_nan_and_no_available_at(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(features_lear, "read_known_at_issue", fake_read({}))
    row = _row(NORMAL)
    assert np.isnan(row[list(COLUMNS[:-7])].to_numpy(dtype=float)).all()
    assert pd.isna(row["available_at"])
    assert row["dow_2"] == 1.0
