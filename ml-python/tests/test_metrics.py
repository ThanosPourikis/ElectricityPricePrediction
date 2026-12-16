"""Scores and the Diebold-Mariano test, against values worked out by hand."""

from datetime import date
from math import sqrt
from statistics import NormalDist

import numpy as np
import pandas as pd
import pytest

from epp.backtest.metrics import (
    daily_abs_errors,
    diebold_mariano,
    hourly_mae,
    interval_scores,
    model_names,
    scores,
)

DAYS = [date(2024, 12, 31), date(2025, 1, 1), date(2025, 1, 2)]
STAMPS = pd.to_datetime(
    [
        "2024-12-31T10:00Z",
        "2024-12-31T11:00Z",
        "2025-01-01T10:00Z",
        "2025-01-01T11:00Z",
        "2025-01-02T10:00Z",
        "2025-01-02T11:00Z",
    ]
)
NAN = float("nan")
ACTUAL = pd.Series([10.0, 20.0, 30.0, 40.0, 50.0, 60.0], index=STAMPS)
FORECASTS = pd.DataFrame(
    {
        "day": [d for d in DAYS for _ in range(2)],
        "ts_utc": STAMPS,
        "yesterday": [12.0, 18.0, 33.0, 36.0, 50.0, 60.0],
        "last_week": [10.0, 25.0, 30.0, 30.0, NAN, 60.0],
        "epf_naive": [11.0, 21.0, 29.0, 41.0, 50.0, 60.0],
    }
)


def _row(table: pd.DataFrame, scope: str, model: str) -> pd.Series:
    return table[(table["scope"] == scope) & (table["model"] == model)].iloc[0]


def test_scores_by_hand_and_the_nan_day_is_excluded_for_every_model() -> None:
    # The last day has a NaN last_week forecast, so it is dropped for all models, including
    # yesterday and epf_naive, which are perfect on it.
    table = scores(FORECASTS, ACTUAL)
    yesterday, last_week, naive = (
        _row(table, "all", m) for m in ("yesterday", "last_week", "epf_naive")
    )
    assert yesterday["mae"] == pytest.approx((2 + 2 + 3 + 4) / 4)
    assert yesterday["rmse"] == pytest.approx(sqrt((4 + 4 + 9 + 16) / 4))
    assert last_week["mae"] == pytest.approx((0 + 5 + 0 + 10) / 4)
    assert last_week["rmse"] == pytest.approx(sqrt((0 + 25 + 0 + 100) / 4))
    assert naive["mae"] == pytest.approx(1.0)
    assert naive["rmse"] == pytest.approx(1.0)
    assert yesterday["rmae"] == pytest.approx(2.75)
    assert last_week["rmae"] == pytest.approx(3.75)
    assert naive["rmae"] == pytest.approx(1.0)
    assert {row["days"] for _, row in table[table["scope"] == "all"].iterrows()} == {2}


def test_scopes_split_by_year_and_by_the_change_to_15_minutes() -> None:
    table = scores(FORECASTS, ACTUAL)
    assert list(table["scope"].unique()) == ["all", "2024", "2025", "before 2025-10-01"]
    assert _row(table, "2024", "yesterday")["mae"] == pytest.approx(2.0)
    assert _row(table, "2025", "yesterday")["mae"] == pytest.approx(3.5)
    assert _row(table, "before 2025-10-01", "last_week")["days"] == 2


def test_the_days_from_2025_11_01_are_a_scope_of_the_scores_and_of_the_bands() -> None:
    # The weights of Chronos-2 came out on 2025-10-30: the scope holds the days after it only.
    days = [date(2025, 10, 31), date(2025, 11, 1), date(2025, 11, 2)]
    stamps = pd.to_datetime(["2025-10-31T10:00Z", "2025-11-01T10:00Z", "2025-11-02T10:00Z"])
    actual = pd.Series([10.0, 20.0, 30.0], index=stamps)
    forecasts = pd.DataFrame(
        {
            "day": days,
            "ts_utc": stamps,
            "epf_naive": [11.0, 21.0, 31.0],
            "epf_naive_p10": [9.0, 19.0, 29.0],
            "epf_naive_p90": [13.0, 23.0, 33.0],
            "ridge": [10.0, 20.0, 34.0],
            "ridge_p10": [8.0, 18.0, 32.0],
            "ridge_p90": [12.0, 22.0, 36.0],
        }
    )
    table = scores(forecasts, actual).set_index(["scope", "model"])
    assert table.loc[("all", "ridge"), "days"] == 3
    assert table.loc[("from 2025-11-01", "ridge"), "days"] == 2
    assert table.loc[("from 2025-11-01", "ridge"), "mae"] == pytest.approx(2.0)
    assert table.loc[("from 2025-11-01", "epf_naive"), "mae"] == pytest.approx(1.0)
    assert table.loc[("from 2025-11-01", "ridge"), "rmae"] == pytest.approx(2.0)
    bands = interval_scores(forecasts, actual).set_index(["scope", "model"])
    assert bands.loc[("from 2025-11-01", "ridge"), "coverage"] == pytest.approx(50.0)
    assert bands.loc[("from 2025-11-01", "epf_naive"), "coverage"] == pytest.approx(100.0)


def test_daily_and_hourly_errors_by_hand() -> None:
    daily = daily_abs_errors(FORECASTS, ACTUAL)
    assert daily.index.tolist() == DAYS[:2]
    assert daily["yesterday"].tolist() == [2.0, 3.5]
    assert daily["last_week"].tolist() == [2.5, 5.0]
    assert daily["epf_naive"].tolist() == [1.0, 1.0]
    # 10:00 UTC is 11:00 in Brussels in winter.
    hours = hourly_mae(FORECASTS, ACTUAL)
    assert hours.index.tolist() == [11, 12]
    assert hours["yesterday"].tolist() == [2.5, 3.0]


def test_a_day_without_actual_prices_is_excluded() -> None:
    table = scores(FORECASTS, ACTUAL.iloc[:2])
    assert _row(table, "all", "yesterday")["days"] == 1


def _dm_by_hand(a: list[float], b: list[float], lags: int = 7) -> float:
    """The statistic from the textbook formula, with plain loops."""
    d = [x - y for x, y in zip(a, b, strict=True)]
    n = len(d)
    mean = sum(d) / n

    def gamma(k: int) -> float:
        return sum((d[t] - mean) * (d[t - k] - mean) for t in range(k, n)) / n

    variance = gamma(0) + 2 * sum((1 - k / (lags + 1)) * gamma(k) for k in range(1, lags + 1))
    return mean / sqrt(variance / n)


def test_dm_on_three_values_by_hand() -> None:
    # Differences 1, 2, 3: mean 2, gamma0 = 2/3, gamma1 = 0, gamma2 = -1/3. Only lags below the
    # sample size count, so the variance is 2/3 - 2 * (1 - 2/8) / 3 = 1/6 and the statistic
    # is 2 / sqrt(1/18).
    statistic, p_value = diebold_mariano([2.0, 4.0, 6.0], [1.0, 2.0, 3.0])
    assert statistic == pytest.approx(2 * sqrt(18))
    assert p_value == pytest.approx(2 * NormalDist().cdf(-2 * sqrt(18)), abs=1e-30)


def test_dm_matches_an_independent_computation() -> None:
    rng = np.random.default_rng(3)
    a = (rng.normal(5.0, 1.0, 60) + np.arange(60) * 0.01).tolist()
    b = rng.normal(5.4, 1.0, 60).tolist()
    statistic, p_value = diebold_mariano(a, b)
    assert statistic == pytest.approx(_dm_by_hand(a, b))
    assert p_value == pytest.approx(2 * (1 - NormalDist().cdf(abs(statistic))))


def test_dm_sign_symmetry_and_identical_losses() -> None:
    better, worse = (
        [1.0, 2.0, 1.5, 2.5, 1.0, 2.0, 1.2, 1.8],
        [3.0, 3.5, 2.5, 4.0, 2.0, 3.0, 2.9, 3.1],
    )
    statistic, p_value = diebold_mariano(better, worse)
    swapped, swapped_p = diebold_mariano(worse, better)
    assert statistic < 0
    assert swapped == pytest.approx(-statistic)
    assert swapped_p == pytest.approx(p_value)
    assert diebold_mariano(better, better) == (0.0, 1.0)


BAND_DAYS = [date(2025, 9, 30), date(2025, 10, 1)]
BAND_STAMPS = pd.to_datetime(
    ["2025-09-30T10:00Z", "2025-09-30T11:00Z", "2025-10-01T10:00Z", "2025-10-01T11:00Z"]
)
BAND_ACTUAL = pd.Series([10.0, 20.0, 30.0, 40.0], index=BAND_STAMPS)
BANDED = pd.DataFrame(
    {
        "day": [d for d in BAND_DAYS for _ in range(2)],
        "ts_utc": BAND_STAMPS,
        "epf_naive": [11.0, 19.0, 31.0, 39.0],
        "epf_naive_p10": [9.0, 17.0, 29.0, 37.0],
        "epf_naive_p90": [13.0, 21.0, 33.0, 41.0],
        "ridge": [10.0, 21.0, 30.0, 36.0],
        "ridge_p10": [8.0, 22.0, 29.0, 35.0],
        "ridge_p90": [12.0, 26.0, 31.0, 38.0],
    }
)


def test_the_models_are_the_columns_that_are_not_keys_or_bands() -> None:
    assert model_names(BANDED) == ["epf_naive", "ridge"]
    assert model_names(FORECASTS) == ["yesterday", "last_week", "epf_naive"]


def test_scores_cover_every_model_in_the_frame() -> None:
    table = scores(BANDED, BAND_ACTUAL)
    assert set(table["model"]) == {"epf_naive", "ridge"}
    assert _row(table, "all", "ridge")["mae"] == pytest.approx((0 + 1 + 0 + 4) / 4)
    assert _row(table, "all", "epf_naive")["rmae"] == pytest.approx(1.0)
    assert _row(table, "all", "ridge")["rmae"] == pytest.approx(1.25 / 1.0)


def test_pinball_loss_and_coverage_by_hand() -> None:
    # The ridge band [8, 12] holds 10, [22, 26] misses 20, [29, 31] holds 30, [35, 38] misses 40.
    # Pinball of P10 and P90 per row: 0.2 and 0.2, 1.8 and 0.6, 0.1 and 0.1, 0.5 and 1.8, whose
    # means are 0.2, 1.2, 0.1 and 1.15.
    table = interval_scores(BANDED, BAND_ACTUAL)
    ridge = table[table["model"] == "ridge"].set_index("scope")
    assert ridge.loc["all", "pinball"] == pytest.approx((0.2 + 1.2 + 0.1 + 1.15) / 4)
    assert ridge.loc["all", "coverage"] == pytest.approx(50.0)
    assert ridge.loc["from 2025-10-01", "pinball"] == pytest.approx((0.1 + 1.15) / 2)
    assert ridge.loc["from 2025-10-01", "coverage"] == pytest.approx(50.0)
    naive = table[table["model"] == "epf_naive"].set_index("scope")
    # [9, 13] holds 10, [17, 21] holds 20, [29, 33] holds 30, [37, 41] holds 40.
    assert naive.loc["all", "coverage"] == pytest.approx(100.0)
    # P10 loses 0.1, 0.3, 0.1 and 0.3 and P90 loses 0.3, 0.1, 0.3 and 0.1: 0.2 per row.
    assert naive.loc["all", "pinball"] == pytest.approx(0.2)


def test_a_day_with_a_nan_band_is_dropped_for_every_model() -> None:
    banded = BANDED.copy()
    banded.loc[2, "ridge_p10"] = float("nan")
    table = interval_scores(banded, BAND_ACTUAL)
    assert set(table["scope"]) == {"all"}
    ridge = table[table["model"] == "ridge"].iloc[0]
    assert ridge["pinball"] == pytest.approx((0.2 + 1.2) / 2)
    assert scores(banded, BAND_ACTUAL).query("scope == 'all'")["days"].tolist() == [1, 1]
