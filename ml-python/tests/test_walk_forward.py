"""The walk-forward: blocks of 7 days, the penalty, the fallback and what the fit may see."""

from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from epp.backtest.walk_forward import (
    MIN_TRAIN_DAYS,
    TUNE_DAYS,
    TooFewTrainingDaysError,
    WalkForwardResult,
    walk_forward,
)
from epp.features import feature_columns
from epp.models.ridge import PENALTIES, RidgeSpec

FIRST = date(2025, 3, 1)
SPEC = RidgeSpec(("base",), 365)
COLUMNS = feature_columns(["base"])
FALLBACK = 777.0


def _frame(first: date, days: int, seed: int = 0) -> pd.DataFrame:
    """Generated rows (96 a day): the target is a linear mix of two features plus noise."""
    rng = np.random.default_rng(seed)
    stamps = [
        (
            first + timedelta(days=n),
            pd.Timestamp(first + timedelta(days=n), tz="UTC") + pd.Timedelta(minutes=15 * s),
            s,
        )
        for n in range(days)
        for s in range(96)
    ]
    frame = pd.DataFrame(stamps, columns=["day", "ts_utc", "slot"])
    frame["available_at"] = frame["ts_utc"]
    for column in COLUMNS:
        frame[column] = rng.normal(0.0, 1.0, len(frame))
    frame["target"] = (
        5.0 * frame["price_d1"] - 3.0 * frame["load_forecast"] + rng.normal(0.0, 0.5, len(frame))
    )
    frame["fallback"] = FALLBACK
    return frame


def _run(frame: pd.DataFrame, first: date, end: date, spec: RidgeSpec = SPEC) -> WalkForwardResult:
    return walk_forward("ridge", spec, frame, first, end)


def _history(days: int = 150) -> tuple[pd.DataFrame, date]:
    """A frame of ``days`` history days and a block of 14 days after them."""
    frame = _frame(FIRST, days + 14)
    return frame, FIRST + timedelta(days=days)


def test_the_blocks_start_at_the_first_day_and_cover_every_day_once() -> None:
    frame, first = _history()
    result = _run(frame, first, first + timedelta(days=10))
    assert [block for block, _ in result.penalties] == [first, first + timedelta(days=7)]
    assert result.forecasts["day"].nunique() == 10
    assert len(result.forecasts) == 960
    assert result.forecasts["ridge"].notna().all()
    assert result.fallback_days == []


def test_the_forecast_follows_the_signal() -> None:
    frame, first = _history()
    result = _run(frame, first, first + timedelta(days=7))
    actual = frame.set_index("ts_utc")["target"].reindex(result.forecasts["ts_utc"])
    assert np.abs(result.forecasts["ridge"].to_numpy() - actual.to_numpy()).mean() < 1.0


def test_it_is_deterministic() -> None:
    frame, first = _history()
    one = _run(frame, first, first + timedelta(days=14))
    two = _run(frame, first, first + timedelta(days=14))
    pd.testing.assert_frame_equal(one.forecasts, two.forecasts)
    assert one.penalties == two.penalties


def test_the_block_and_later_days_never_reach_the_fit_or_the_penalty() -> None:
    frame, first = _history()
    before = _run(frame, first, first + timedelta(days=7))
    changed = frame.copy()
    after_block = changed["day"] >= first
    # The targets of the block and of every later day, and the features after the block.
    changed.loc[after_block, "target"] = changed.loc[after_block, "target"] * -1e6 + 1e9
    later = changed["day"] >= first + timedelta(days=7)
    changed.loc[later, COLUMNS] = 1e9
    after = _run(changed, first, first + timedelta(days=7))
    assert before.penalties == after.penalties
    pd.testing.assert_frame_equal(before.forecasts, after.forecasts)


def test_the_penalty_is_chosen_on_the_28_days_before_the_block() -> None:
    frame, first = _history()
    chosen = _run(frame, first, first + timedelta(days=7)).penalties[0][1]
    # Flip the sign of the targets of the 28 days before the block: a fit on the earlier days is
    # now wrong there, and the penalty that shrinks the most wins.
    flipped = frame.copy()
    tune = (flipped["day"] >= first - timedelta(days=TUNE_DAYS)) & (flipped["day"] < first)
    flipped.loc[tune, "target"] *= -1
    assert chosen == PENALTIES[0]
    assert _run(flipped, first, first + timedelta(days=7)).penalties[0][1] == PENALTIES[-1]


def test_the_penalty_is_chosen_on_days_the_fit_has_not_seen() -> None:
    # The target is noise, so no model can learn it. Fitted on the days before the 28 and scored
    # on the 28, the strongest penalty wins. If the 28 days were in the fit too, the weakest would
    # win, because it follows the noise of the days it is scored on the most.
    frame, first = _history()
    frame["target"] = np.random.default_rng(5).normal(0.0, 1.0, len(frame))
    assert _run(frame, first, first + timedelta(days=7)).penalties[0][1] == PENALTIES[-1]


def test_the_model_is_fitted_on_the_days_that_end_the_day_before_the_block() -> None:
    frame = _frame(FIRST, 260)
    spec = RidgeSpec(("base",), 100)
    first = FIRST + timedelta(days=200)
    base = _run(frame, first, first + timedelta(days=7), spec).forecasts

    def with_target_changed(day: date) -> pd.DataFrame:
        other = frame.copy()
        other.loc[other["day"] == day, "target"] += 500.0
        return _run(other, first, first + timedelta(days=7), spec).forecasts

    # The window is the 100 days first-100 to first-1: the day before it is not used, its first is.
    outside = with_target_changed(first - timedelta(days=101))
    pd.testing.assert_frame_equal(base, outside)
    inside = with_target_changed(first - timedelta(days=100))
    assert not np.allclose(base["ridge"], inside["ridge"])
    last = with_target_changed(first - timedelta(days=1))
    assert not np.allclose(base["ridge"], last["ridge"])


def test_a_day_with_a_nan_feature_gets_the_fallback_and_is_counted() -> None:
    frame, first = _history()
    broken = first + timedelta(days=2)
    frame.loc[(frame["day"] == broken) & (frame["slot"] == 40), "res_forecast"] = np.nan
    result = _run(frame, first, first + timedelta(days=7))
    assert result.fallback_days == [broken]
    day = result.forecasts[result.forecasts["day"] == broken]
    assert (day["ridge"] == FALLBACK).all()
    other = result.forecasts[result.forecasts["day"] != broken]
    assert (other["ridge"] != FALLBACK).all()


def test_a_nan_feature_of_another_variant_is_not_a_fallback() -> None:
    frame, first = _history()
    frame["extra"] = np.nan
    result = _run(frame, first, first + timedelta(days=7))
    assert result.fallback_days == []


def test_a_day_with_a_nan_feature_or_target_is_not_a_training_day() -> None:
    frame = _frame(FIRST, MIN_TRAIN_DAYS + 7)
    first = FIRST + timedelta(days=MIN_TRAIN_DAYS)
    assert len(_run(frame, first, first + timedelta(days=7)).penalties) == 1
    for column, day in (("price_d1", 10), ("target", 20)):
        broken = frame.copy()
        broken.loc[
            (broken["day"] == FIRST + timedelta(days=day)) & (broken["slot"] == 3), column
        ] = np.nan
        with pytest.raises(TooFewTrainingDaysError, match="ridge: 89 complete training days"):
            _run(broken, first, first + timedelta(days=7))


def test_too_few_training_days_raises_with_the_model_the_block_and_the_count() -> None:
    frame = _frame(FIRST, 60)
    first = FIRST + timedelta(days=50)
    with pytest.raises(TooFewTrainingDaysError) as raised:
        _run(frame, first, first + timedelta(days=7))
    message = str(raised.value)
    assert "ridge" in message
    assert str(first) in message
    assert "50 complete training days" in message


def test_no_complete_day_in_the_last_28_days_raises_too() -> None:
    frame = _frame(FIRST, 200)
    first = FIRST + timedelta(days=190)
    gap = (frame["day"] >= first - timedelta(days=TUNE_DAYS)) & (frame["day"] < first)
    frame.loc[gap & (frame["slot"] == 0), "target"] = np.nan
    with pytest.raises(TooFewTrainingDaysError, match="ridge"):
        _run(frame, first, first + timedelta(days=7))


def test_the_ridge_forecasts_are_pinned_to_numbers_stored_from_before_lear_shared_the_walk() -> (
    None
):
    frame, first = _history()
    broken = first + timedelta(days=9)
    frame.loc[(frame["day"] == broken) & (frame["slot"] == 5), "res_forecast"] = np.nan
    result = _run(frame, first, first + timedelta(days=14))
    forecast = result.forecasts["ridge"].to_numpy()
    assert forecast.sum() == pytest.approx(74572.81195641878, rel=1e-12)
    assert forecast[[0, 1000, -1]] == pytest.approx(
        [-3.2449839358417334, -9.469361848894039, 7.4479050504479], rel=1e-12
    )
    assert result.penalties == [(first, 0.1), (first + timedelta(days=7), 0.1)]
    assert result.fallback_days == [broken]
    assert result.kept_inputs == []
