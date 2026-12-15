"""The wall-clock slots of a delivery day and the baseline forecasts built from them."""

import logging
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import cast

import numpy as np
import pandas as pd
import pytest

from epp.backtest import baselines
from epp.backtest.baselines import forecast_baselines
from epp.slots import MissingPricesError, day_slots, expand_quarter_hours, to_intervals
from epp.store.observations import Connection, Snapshot
from epp.timegrid import MARKET_TZ, day_bounds

SNAPSHOT = Snapshot(cast("Connection", None), datetime(2100, 1, 1, tzinfo=UTC))
NORMAL, SPRING, AUTUMN = date(2025, 6, 11), date(2025, 3, 30), date(2025, 10, 26)


def _prices(day: date, value: Callable[[int, int], float]) -> pd.Series:
    """Prices of the real quarter-hours of ``day``; ``value`` gets the wall-clock slot and fold."""
    start, end = day_bounds(day, MARKET_TZ)
    index = pd.date_range(start, end, freq="15min", inclusive="left")
    local = index.tz_convert(MARKET_TZ)
    values = [value(stamp.hour * 4 + stamp.minute // 15, stamp.fold) for stamp in local]
    return pd.Series(values, index=index)


def test_a_normal_day_is_its_96_slots() -> None:
    prices = _prices(NORMAL, lambda slot, _fold: float(slot))
    assert len(prices) == 96
    np.testing.assert_array_equal(day_slots(prices, NORMAL), np.arange(96))


def test_the_missing_spring_hour_is_interpolated() -> None:
    prices = _prices(SPRING, lambda slot, _fold: float(slot) ** 2)
    assert len(prices) == 92
    slots = day_slots(prices, SPRING)
    assert len(slots) == 96
    # The slots 02:00 to 02:45 do not exist: a line from 01:45 (49) to 03:00 (144).
    np.testing.assert_allclose(slots[8:12], [68, 87, 106, 125])
    np.testing.assert_array_equal(slots[:8], np.arange(8) ** 2)
    np.testing.assert_array_equal(slots[12:], np.arange(12, 96) ** 2)


def test_the_repeated_autumn_hour_is_the_mean_of_its_occurrences() -> None:
    prices = _prices(AUTUMN, lambda slot, fold: slot + 10.0 * fold)
    assert len(prices) == 100
    slots = day_slots(prices, AUTUMN)
    np.testing.assert_array_equal(slots[:8], np.arange(8))
    np.testing.assert_array_equal(slots[8:12], np.arange(8, 12) + 5)
    np.testing.assert_array_equal(slots[12:], np.arange(12, 96))


@pytest.mark.parametrize(
    ("day", "count"),
    [(NORMAL, 96), (SPRING, 92), (AUTUMN, 100)],
    ids=["normal", "spring", "autumn"],
)
def test_slots_map_back_to_the_real_intervals(day: date, count: int) -> None:
    prices = _prices(day, lambda slot, _fold: float(slot) + 1)
    back = to_intervals(day_slots(prices, day), day)
    assert len(back) == count
    pd.testing.assert_series_equal(back, prices, check_names=False, check_freq=False)


@pytest.mark.parametrize("day", [date(2025, 3, 31), date(2025, 10, 27)], ids=str)
def test_the_day_after_a_clock_change_starts_at_its_own_midnight(day: date) -> None:
    prices = _prices(day, lambda slot, _fold: float(slot))
    np.testing.assert_array_equal(day_slots(prices, day), np.arange(96))
    # Midnight in Brussels: 22:00 UTC in summer time and 23:00 UTC in winter time.
    expected_hour = 22 if day.month == 3 else 23
    first = to_intervals(day_slots(prices, day), day).index[0]
    assert (first.day, first.hour) == ((day - timedelta(days=1)).day, expected_hour)


def test_a_day_with_a_missing_quarter_hour_is_refused_by_name() -> None:
    prices = _prices(NORMAL, lambda slot, _fold: float(slot)).drop(
        pd.Timestamp("2025-06-10T22:15:00Z")
    )
    with pytest.raises(MissingPricesError, match="2025-06-11: 1 of 96"):
        day_slots(prices, NORMAL)


def test_hourly_rows_are_repeated_as_quarter_hours() -> None:
    frame = pd.DataFrame(
        {
            "ts_utc": pd.to_datetime(["2025-09-30T10:00Z", "2025-10-01T10:00Z"]),
            "value": [5.0, 7.0],
            "resolution_minutes": [60, 15],
        }
    )
    expanded = expand_quarter_hours(frame)
    assert expanded["value"].tolist() == [5.0] * 4 + [7.0]
    assert expanded["ts_utc"].iloc[:4].tolist() == list(
        pd.date_range("2025-09-30T10:00Z", periods=4, freq="15min")
    )
    assert (expanded["resolution_minutes"] == 15).all()


def _fake_read(
    missing: tuple[date, ...] = (),
) -> Callable[..., pd.DataFrame]:
    """Stand in for the store: hourly prices of each reference day, equal to its ordinal."""

    def read(
        _conn: object, _series: list[str], days: list[date], *, days_back: int
    ) -> pd.DataFrame:
        rows = []
        for day in days:
            for back in range(1, days_back + 1):
                reference = day - timedelta(days=back)
                if reference in missing:
                    continue
                start, end = day_bounds(reference, MARKET_TZ)
                for hour in range(int((end - start) / timedelta(hours=1))):
                    rows.append((day, start + timedelta(hours=hour), float(reference.toordinal())))
        frame = pd.DataFrame(rows, columns=["day", "ts_utc", "value"])
        frame["ts_utc"] = pd.to_datetime(frame["ts_utc"], utc=True)
        frame["resolution_minutes"] = 60
        return frame

    return read


@pytest.mark.parametrize("offset", range(7), ids=lambda n: date(2025, 6, 2 + n).strftime("%A"))
def test_epf_naive_uses_last_week_on_monday_saturday_and_sunday(
    monkeypatch: pytest.MonkeyPatch, offset: int
) -> None:
    monkeypatch.setattr(baselines, "read_known_at_issue", _fake_read())
    day = date(2025, 6, 2) + timedelta(days=offset)  # 2025-06-02 is a Monday
    frame = forecast_baselines(SNAPSHOT, [day])
    assert len(frame) == 96
    yesterday = float((day - timedelta(days=1)).toordinal())
    last_week = float((day - timedelta(days=7)).toordinal())
    assert (frame["yesterday"] == yesterday).all()
    assert (frame["last_week"] == last_week).all()
    expected = last_week if day.weekday() in (0, 5, 6) else yesterday
    assert (frame["epf_naive"] == expected).all()


def test_a_day_without_its_reference_days_is_nan_and_warned_about(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    days = [date(2025, 6, 10), date(2025, 6, 11), date(2025, 6, 12)]
    monkeypatch.setattr(baselines, "read_known_at_issue", _fake_read(missing=(date(2025, 6, 4),)))
    with caplog.at_level(logging.WARNING):
        frame = forecast_baselines(SNAPSHOT, days)
    nan_days = frame.loc[frame["epf_naive"].isna(), "day"].unique()
    assert list(nan_days) == [date(2025, 6, 11)]
    assert frame.loc[frame["day"] == date(2025, 6, 11), list(baselines.MODELS)].isna().all().all()
    assert frame.loc[frame["day"] != date(2025, 6, 11), list(baselines.MODELS)].notna().all().all()
    assert "1 days have no baseline forecast" in caplog.text
    assert "2025-06-11" in caplog.text
