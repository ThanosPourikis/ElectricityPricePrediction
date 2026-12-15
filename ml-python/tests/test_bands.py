"""The P10 and P90 bands, worked out by hand."""

from datetime import date, timedelta

import numpy as np
import pandas as pd

from epp.backtest.bands import BAND_DAYS, add_bands

START = date(2025, 1, 1)
FORECAST = 100.0
# Four quarter-hours of Brussels hour 0 and four of hour 1 on each of 60 days.
STAMPS = [
    pd.Timestamp(START + timedelta(days=n), tz="Europe/Brussels") + pd.Timedelta(minutes=15 * q)
    for n in range(60)
    for q in range(8)
]


def _frame() -> tuple[pd.DataFrame, pd.Series]:
    """A model that always forecasts 100, and prices that are off by ``n`` or ``-2n`` on day n."""
    stamps = pd.DatetimeIndex(STAMPS).tz_convert("UTC")
    day_no = np.repeat(np.arange(60), 8)
    forecasts = pd.DataFrame(
        {"day": [START + timedelta(days=int(n)) for n in day_no], "ts_utc": stamps, "m": FORECAST}
    )
    hour_one = np.tile([0, 0, 0, 0, 1, 1, 1, 1], 60)
    error = np.where(hour_one == 0, day_no, -2.0 * day_no)
    return forecasts, pd.Series(FORECAST + error, index=stamps)


def _band(result: pd.DataFrame, day: int, hour: int) -> tuple[float, float]:
    rows = result[result["day"] == START + timedelta(days=day)].iloc[hour * 4 : hour * 4 + 4]
    assert rows["m_p10"].nunique() == 1
    return float(rows["m_p10"].iloc[0]), float(rows["m_p90"].iloc[0])


def test_the_band_is_the_forecast_plus_the_quantiles_of_the_errors_of_the_56_days_before() -> None:
    forecasts, actual = _frame()
    result = add_bands(forecasts, actual, ["m"], START + timedelta(days=BAND_DAYS))
    assert sorted(result["day"].unique()) == [START + timedelta(days=n) for n in range(56, 60)]
    assert list(result.columns) == ["day", "ts_utc", "m", "m_p10", "m_p90"]
    # Day 57: errors of the days 1 to 56. Hour 0 has the values 1..56 four times each: the 10%
    # quantile is at position 0.1 * 223 = 22.3, in the group of the value 6, and the 90% quantile
    # at 200.7, in the group of 51. Hour 1 has -2 times that, so the roles swap.
    assert _band(result, 57, 0) == (FORECAST + 6, FORECAST + 51)
    assert _band(result, 57, 1) == (FORECAST - 2 * 51, FORECAST - 2 * 6)


def _set_days(actual: pd.Series, days: range, value: float) -> pd.Series:
    """Return ``actual`` with the prices of the days (numbers from the start) set to ``value``."""
    changed = actual.copy()
    changed[np.repeat([n in days for n in range(60)], 8)] = value
    return changed


def test_the_day_itself_and_later_days_never_change_its_band() -> None:
    forecasts, actual = _frame()
    first = START + timedelta(days=58)
    before = add_bands(forecasts, actual, ["m"], first)
    after = add_bands(forecasts, _set_days(actual, range(58, 60), 1e9), ["m"], first)
    columns = ["m_p10", "m_p90"]
    day_58 = before["day"] == first
    pd.testing.assert_frame_equal(before[day_58][columns], after[day_58][columns])
    # The day before does count: a change of day 57 moves the band of day 58.
    moved = add_bands(forecasts, _set_days(actual, range(57, 58), 1e9), ["m"], first)
    assert not before[day_58][columns].equals(moved[day_58][columns])


def test_the_window_is_the_56_days_before_not_more() -> None:
    forecasts, actual = _frame()
    first = START + timedelta(days=58)
    before = add_bands(forecasts, actual, ["m"], first)
    # Day 1 is the 57th day before day 58: no effect. Day 2 is the 56th: it is in the window.
    outside = add_bands(forecasts, _set_days(actual, range(1, 2), 1e9), ["m"], first)
    inside = add_bands(forecasts, _set_days(actual, range(2, 3), 1e9), ["m"], first)
    day_58 = before["day"] == first
    pd.testing.assert_frame_equal(before[day_58], outside[day_58])
    assert not before[day_58].equals(inside[day_58])


def test_a_forecast_that_is_nan_leaves_no_error_and_a_model_without_errors_has_no_band() -> None:
    forecasts, actual = _frame()
    forecasts.loc[forecasts["day"] < START + timedelta(days=58), "m"] = np.nan
    result = add_bands(forecasts, actual, ["m"], START + timedelta(days=58))
    first_day = result["day"] == START + timedelta(days=58)
    assert result.loc[first_day, ["m_p10", "m_p90"]].isna().all().all()
    forecasts["m"] = FORECAST
    forecasts.loc[forecasts["day"] == START + timedelta(days=10), "m"] = np.nan
    full = add_bands(forecasts, actual, ["m"], START + timedelta(days=58))
    assert full[["m_p10", "m_p90"]].notna().all().all()


def test_bands_are_made_for_every_model() -> None:
    forecasts, actual = _frame()
    forecasts["other"] = forecasts["m"] + 10.0
    result = add_bands(forecasts, actual, ["m", "other"], START + timedelta(days=58))
    # A forecast 10 higher has errors 10 lower, so the same band.
    assert (result["other_p10"] == result["m_p10"]).all()
    assert (result["other_p90"] == result["m_p90"]).all()
    assert (result["m_p10"] <= result["m_p90"]).all()


def test_the_repeated_autumn_hour_pools_its_eight_errors() -> None:
    autumn, after = date(2025, 10, 26), date(2025, 10, 27)
    stamps = pd.date_range(
        pd.Timestamp(autumn, tz="Europe/Brussels"), periods=196, freq="15min"
    ).tz_convert("UTC")
    days = [autumn] * 100 + [after] * 96
    forecasts = pd.DataFrame({"day": days, "ts_utc": stamps, "m": FORECAST})
    # The error of the quarter-hour number n of the autumn day is n, and 0 on the next day.
    actual = pd.Series(FORECAST + np.r_[np.arange(100.0), np.zeros(96)], index=stamps)
    result = add_bands(forecasts, actual, ["m"], after)
    hour_two = result.iloc[8:12]
    # Brussels hour 2 of the autumn day holds the errors 8 to 15: quantiles 8.7 and 14.3.
    np.testing.assert_allclose(hour_two["m_p10"], FORECAST + 8.7)
    np.testing.assert_allclose(hour_two["m_p90"], FORECAST + 14.3)


def test_a_model_with_its_own_band_keeps_it_and_a_fallback_day_gets_the_naive_band() -> None:
    forecasts, actual = _frame()
    forecasts["epf_naive"] = forecasts["m"] + 5.0
    day = forecasts["day"]
    fallback, own = START + timedelta(days=58), START + timedelta(days=59)
    # A model that forecasts a distribution: its band is its own, and it fell back on one day.
    forecasts["d"] = np.where(day == fallback, forecasts["epf_naive"], forecasts["m"] + 1.0)
    forecasts["d_p10"] = np.where(day == fallback, np.nan, forecasts["d"] - 3.0)
    forecasts["d_p90"] = np.where(day == fallback, np.nan, forecasts["d"] + 4.0)
    result = add_bands(forecasts, actual, ["epf_naive", "m", "d"], fallback)
    mine = result[result["day"] == own]
    np.testing.assert_array_equal(mine["d_p10"], mine["d"] - 3.0)
    np.testing.assert_array_equal(mine["d_p90"], mine["d"] + 4.0)
    naive = result[result["day"] == fallback]
    np.testing.assert_array_equal(naive["d"], naive["epf_naive"])
    np.testing.assert_array_equal(naive["d_p10"], naive["epf_naive_p10"])
    np.testing.assert_array_equal(naive["d_p90"], naive["epf_naive_p90"])
    # The others still get the band of their past errors.
    assert not np.allclose(mine["m_p10"], mine["m"] - 3.0)
    assert result[["d_p10", "d_p90", "m_p10", "m_p90"]].notna().all().all()
    assert list(result.columns).count("d_p10") == 1
