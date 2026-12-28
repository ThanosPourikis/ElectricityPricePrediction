"""The price regimes and their scores, against values worked out by hand."""

from datetime import date, timedelta

import pandas as pd
import pytest

from epp.backtest.regimes import price_regimes, regime_scores, spike_thresholds
from epp.slots import intervals

DAY = date(2025, 6, 11)


def _history(day: date = DAY, days: int = 365) -> pd.Series:
    """Prices of the ``days`` before ``day``: 1 to 96 on every day."""
    parts = []
    for back in range(1, days + 1):
        stamps = intervals(day - timedelta(days=back))
        parts.append(pd.Series(range(1, len(stamps) + 1), index=stamps, dtype=float))
    return pd.concat(parts).sort_index()


def _prices(values: list[float]) -> pd.Series:
    """The history and the first prices of ``DAY``, the rest of the day at 50."""
    stamps = intervals(DAY)
    rest = [50.0] * (len(stamps) - len(values))
    return pd.concat([_history(), pd.Series(values + rest, index=stamps)])


def _forecasts(value: float) -> pd.DataFrame:
    stamps = intervals(DAY)
    return pd.DataFrame(
        {
            "ts_utc": stamps,
            "day": str(DAY),
            "lear": value,
            "lear_p10": value - 10,
            "lear_p90": value + 10,
        }
    )


def test_the_threshold_comes_from_the_365_days_before_and_not_from_the_day() -> None:
    plain = spike_thresholds(_prices([]), [DAY])[DAY]
    # The clock changes add or drop a few values, so the quantile is near 0.95 of 96.
    assert plain == pytest.approx(91.0, abs=1.0)
    assert spike_thresholds(_prices([10_000.0] * 96), [DAY]) == {DAY: plain}


def test_a_day_with_less_than_365_days_of_prices_before_it_has_no_threshold() -> None:
    assert spike_thresholds(_history(days=364), [DAY]) == {}
    assert price_regimes(_forecasts(50.0), _history(days=364)).isna().all()


def test_zero_is_negative_or_zero_and_the_threshold_itself_is_ordinary() -> None:
    threshold = spike_thresholds(_prices([]), [DAY])[DAY]
    actual = _prices([-5.0, 0.0, 0.01, threshold, threshold + 0.01])
    found = price_regimes(_forecasts(50.0), actual).tolist()
    assert found[:5] == ["negative or zero", "negative or zero", "ordinary", "ordinary", "spike"]


def test_the_scores_of_each_regime_match_the_hand_calculation() -> None:
    actual = _prices([-10.0, 0.0, 200.0])
    table = regime_scores(_forecasts(50.0), actual).set_index("regime")
    low = table.loc["negative or zero"]
    # Errors 60 and 50. P10 is 40, above both prices: loss 0.9 * 50 and 0.9 * 40. P90 is 60:
    # loss 0.1 * 70 and 0.1 * 60. The mean of the four is 23.5.
    assert (low["intervals"], low["mae"], low["bias"]) == (2, 55.0, 55.0)
    assert (low["pinball"], low["coverage"]) == (pytest.approx(23.5), 0.0)
    spike = table.loc["spike"]
    assert (spike["intervals"], spike["mae"], spike["bias"]) == (1, 150.0, -150.0)
    assert (table.loc["ordinary"]["intervals"], table.loc["ordinary"]["mae"]) == (93, 0.0)
    assert table.loc["ordinary"]["coverage"] == 100.0


def test_a_regime_without_an_interval_has_no_row() -> None:
    assert regime_scores(_forecasts(50.0), _prices([]))["regime"].tolist() == ["ordinary"]
