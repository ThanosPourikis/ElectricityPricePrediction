"""LEAR: the transform, the slot models, and the walk-forward on generated data."""

import warnings
from datetime import date, timedelta
from typing import Literal

import numpy as np
import pandas as pd
import pytest
from sklearn.exceptions import ConvergenceWarning
from sklearn.linear_model import Lasso, LassoLarsIC

from epp.backtest.walk_forward import TooFewTrainingDaysError, WalkForwardResult, walk_forward
from epp.features_lear import COLUMNS, DOW_COLUMNS
from epp.models import SPECS
from epp.models import lear as lear_module
from epp.models.lear import (
    MIN_TRAIN_DAYS,
    LearSpec,
    fit_slots,
    mean_kept,
    predict_slots,
)
from epp.models.ridge import HISTORY_START
from epp.models.scaling import RobustAsinh, transform_inputs

SLOTS = 4
WIDTH = 5 + len(DOW_COLUMNS)
FIRST = date(2025, 1, 1)
FALLBACK = 777.0
# More days than the 247 inputs, as the real minimum is, and fewer to keep the tests quick.
TEST_MIN_DAYS = 250


def test_the_variants_are_the_ones_of_the_plan() -> None:
    assert {"lear": LearSpec(730), "lear_short": LearSpec(365)} == lear_module.SPECS
    # Every family is in the one registry the CLI reads.
    assert SPECS["lear_short"] == LearSpec(365)
    assert {"ridge", "ridge_full", "lear", "lear_short"} <= set(SPECS)
    assert MIN_TRAIN_DAYS == 300


def test_the_first_training_day_is_the_window_or_the_start_of_the_history() -> None:
    assert LearSpec(730).first_train_day(date(2026, 6, 1)) == date(2024, 6, 1)
    assert LearSpec(730).first_train_day(date(2021, 3, 1)) == HISTORY_START


def test_the_transform_by_hand() -> None:
    column = np.array([[1.0], [2.0], [3.0], [4.0], [100.0]])
    transform = RobustAsinh.fit(column)
    # The median is 3 and the MAD is 1, which is 1 / 0.6745 of a standard deviation.
    assert transform.centre == pytest.approx([3.0])
    assert transform.scale == pytest.approx([1.0 / 0.6745])
    forward = transform.forward(column)[:, 0]
    assert forward[2] == 0.0
    assert forward[3] == pytest.approx(np.arcsinh(0.6745))
    assert forward[1] == pytest.approx(-forward[3])
    assert forward[4] == pytest.approx(np.arcsinh(97 * 0.6745))


def test_the_transform_and_its_inverse_round_trip() -> None:
    rng = np.random.default_rng(0)
    values = rng.normal(50.0, 400.0, (200, 6)) ** 3 / 1e4
    transform = RobustAsinh.fit(values)
    np.testing.assert_allclose(transform.inverse(transform.forward(values)), values, rtol=1e-9)
    # The transform is monotone per column.
    assert (np.diff(transform.forward(np.sort(values, axis=0)), axis=0) >= 0).all()


def test_a_column_with_mad_zero_is_centred_only_and_still_inverts() -> None:
    # More than half of the values are 5, so the median is 5 and the MAD is 0.
    values = np.array([[5.0, 1.0], [5.0, 2.0], [5.0, 3.0], [5.0, 4.0], [9.0, 5.0]])
    transform = RobustAsinh.fit(values)
    assert transform.scale == pytest.approx([1.0, 1.0 / 0.6745])
    assert transform.centre.tolist() == [5.0, 3.0]
    forward = transform.forward(values)
    assert forward[4, 0] == pytest.approx(np.arcsinh(4.0))
    assert np.isfinite(forward).all()
    np.testing.assert_allclose(transform.inverse(forward), values)


def _days(count: int, seed: int) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Rows of ``SLOTS`` slots for ``count`` days. The target of a slot mixes two inputs.

    Returns the features, the target, the slots and the day of each row.
    """
    rng = np.random.default_rng(seed)
    inputs = rng.normal(100.0, 30.0, (count, WIDTH))
    inputs[:, -7:] = np.eye(7)[np.arange(count) % 7]
    features = np.repeat(inputs, SLOTS, axis=0)
    slots = np.tile(np.arange(SLOTS), count)
    days = np.repeat(np.arange(count), SLOTS)
    target = (1.0 + slots) * 0.5 * features[:, 0] - 0.5 * features[:, 1]
    return features, target + rng.normal(0.0, 1.0, len(target)), slots, days


def test_each_slot_has_its_own_model_and_keeps_only_the_inputs_that_matter() -> None:
    features, target, slots, days = _days(400, 1)
    models = fit_slots(features, target, slots, days)
    assert sorted(models) == list(range(SLOTS))
    # The target of slot s depends on 2 of the 12 inputs.
    for model in models.values():
        weights = model.weights
        assert set(np.argsort(-np.abs(weights))[:2]) == {0, 1}
        assert np.count_nonzero(weights) <= 8
    assert 2 <= mean_kept(models) <= 8
    forecast = predict_slots(models, features, slots)
    assert np.abs(forecast - target).mean() < 0.15 * np.abs(target - np.median(target)).mean()


def test_the_transforms_are_fitted_on_the_training_rows_of_the_slot_only() -> None:
    features, target, slots, days = _days(300, 2)
    models = fit_slots(features, target, slots, days)
    for slot, model in models.items():
        rows = slots == slot
        np.testing.assert_allclose(model.inputs.centre, np.median(features[rows][:, :-7], axis=0))
        assert model.target.centre == pytest.approx([np.median(target[rows])])


def test_the_weekday_dummies_are_not_scaled() -> None:
    features, target, slots, days = _days(300, 3)
    models = fit_slots(features, target, slots, days)
    model = models[0]
    assert len(model.inputs.centre) == WIDTH - 7
    probe = features[:5].copy()
    scaled = transform_inputs(model.inputs, probe)
    np.testing.assert_array_equal(scaled[:, -7:], probe[:, -7:])
    assert not np.allclose(scaled[:, :-7], probe[:, :-7])


def test_rows_after_the_training_rows_cannot_change_the_fitted_model() -> None:
    features, target, slots, days = _days(400, 4)
    train = days < 300
    before = fit_slots(features[train], target[train], slots[train], days[train])
    # Extreme values after the training rows exist, but are not given to the fit.
    features[~train], target[~train] = 1e9, -1e9
    after = fit_slots(features[train], target[train], slots[train], days[train])
    probe, probe_slots = features[: SLOTS * 3].copy(), slots[: SLOTS * 3]
    probe[:, :-7] = 80.0
    np.testing.assert_array_equal(
        predict_slots(before, probe, probe_slots), predict_slots(after, probe, probe_slots)
    )
    for slot in before:
        np.testing.assert_array_equal(before[slot].weights, after[slot].weights)


def test_a_day_with_two_rows_of_a_slot_counts_once_with_the_mean_price() -> None:
    features, target, slots, days = _days(300, 5)
    # The repeated autumn hour: day 10 has a second row of slot 1 with another price.
    extra = np.flatnonzero((days == 10) & (slots == 1))[0]
    twice = (
        np.vstack([features, features[extra]]),
        np.append(target, target[extra] + 40.0),
        np.append(slots, 1),
        np.append(days, 10),
    )
    once_target = target.copy()
    once_target[extra] += 20.0
    with_two = fit_slots(*twice)
    with_one = fit_slots(features, once_target, slots, days)
    probe = features[:SLOTS]
    np.testing.assert_allclose(
        predict_slots(with_two, probe, slots[:SLOTS]), predict_slots(with_one, probe, slots[:SLOTS])
    )


def _one_slot_at_a_time(
    features: np.ndarray, target: np.ndarray, slots: np.ndarray
) -> tuple[list[float], np.ndarray]:
    """Fit each slot alone with the plain scikit-learn estimators, and return alphas and forecasts.

    This is what the model did before it shared the work of the slots.
    """
    alphas: list[float] = []
    forecasts = np.full(len(features), np.nan)
    for slot in np.unique(slots):
        rows = slots == slot
        inputs, scaled = (
            RobustAsinh.fit(features[rows][:, :-7]),
            RobustAsinh.fit(target[rows, None]),
        )
        x = np.hstack([inputs.forward(features[rows][:, :-7]), features[rows][:, -7:]])
        y = scaled.forward(target[rows, None])[:, 0]
        alpha = float(LassoLarsIC(criterion="aic").fit(x, y).alpha_)
        alphas.append(alpha)
        with warnings.catch_warnings():
            warnings.filterwarnings("ignore", category=ConvergenceWarning)
            lasso = Lasso(alpha=alpha, max_iter=lear_module.LASSO_MAX_ITER).fit(x, y)
        forecasts[rows] = scaled.inverse(lasso.predict(x)[:, None])[:, 0]
    return alphas, forecasts


def test_the_shared_work_gives_the_penalties_and_forecasts_of_one_fit_per_slot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    features, target, slots, days = _days(300, 6)
    # A clock change: slot 1 has no row on day 20, so it trains on other days than the rest.
    keep = ~((days == 20) & (slots == 1))
    features, target, slots, days = features[keep], target[keep], slots[keep], days[keep]
    alphas: list[float] = []

    def recording(
        *, criterion: Literal["aic"], precompute: np.ndarray, noise_variance: float
    ) -> LassoLarsIC:
        model = LassoLarsIC(
            criterion=criterion, precompute=precompute, noise_variance=noise_variance
        )
        fit = model.fit

        def fit_and_record(x: np.ndarray, y: np.ndarray) -> LassoLarsIC:
            alphas.append(float(fit(x, y).alpha_))
            return model

        model.fit = fit_and_record
        return model

    monkeypatch.setattr(lear_module, "LassoLarsIC", recording)
    forecast = predict_slots(fit_slots(features, target, slots, days), features, slots)
    expected_alphas, expected = _one_slot_at_a_time(features, target, slots)
    # The slots that share their days are fitted first, so the order of the alphas differs.
    np.testing.assert_allclose(sorted(alphas), sorted(expected_alphas), rtol=1e-6)
    np.testing.assert_allclose(forecast, expected, atol=1e-6)


def _frame(days: int, seed: int = 0) -> pd.DataFrame:
    """Generated rows (``SLOTS`` a day, one hour): the target is half of D-1 and half of D-7."""
    rng = np.random.default_rng(seed)
    first = pd.Timestamp(FIRST, tz="UTC")
    stamps = [
        (FIRST + timedelta(days=n), first + pd.Timedelta(days=n, minutes=15 * s), s)
        for n in range(days)
        for s in range(SLOTS)
    ]
    frame = pd.DataFrame(stamps, columns=["day", "ts_utc", "slot"])
    inputs = rng.normal(100.0, 30.0, (days, len(COLUMNS)))
    inputs[:, -7:] = np.eye(7)[np.arange(days) % 7]
    frame = frame.join(pd.DataFrame(np.repeat(inputs, SLOTS, axis=0), columns=list(COLUMNS)))
    frame["target"] = (
        0.5 * frame["price_d1_h00"] + 0.5 * frame["price_d7_h00"] + rng.normal(0.0, 2.0, len(frame))
    )
    frame["fallback"] = FALLBACK
    return frame


@pytest.fixture(autouse=True)
def _small_minimum(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(lear_module, "MIN_TRAIN_DAYS", TEST_MIN_DAYS)


def _run(
    frame: pd.DataFrame, first: date, end: date, spec: LearSpec | None = None
) -> WalkForwardResult:
    return walk_forward("lear", spec or LearSpec(730), frame, first, end)


def _history(days: int = TEST_MIN_DAYS + 10) -> tuple[pd.DataFrame, date]:
    return _frame(days + 14), FIRST + timedelta(days=days)


def test_lear_recovers_a_known_mix_of_inputs_far_better_than_the_naive() -> None:
    frame, first = _history()
    result = _run(frame, first, first + timedelta(days=7))
    assert result.penalties == []
    assert [block for block, _ in result.kept_inputs] == [first]
    assert result.kept_inputs[0][1] >= 2
    forecast = result.forecasts.set_index("ts_utc")["lear"]
    block = frame.set_index("ts_utc").loc[forecast.index]
    naive = block["price_d1_h00"]
    lear_mae = float(np.abs(forecast - block["target"]).mean())
    naive_mae = float(np.abs(naive - block["target"]).mean())
    assert lear_mae < naive_mae / 3
    assert lear_mae < 8.0


def test_it_is_deterministic() -> None:
    frame, first = _history()
    one = _run(frame, first, first + timedelta(days=14))
    two = _run(frame, first, first + timedelta(days=14))
    pd.testing.assert_frame_equal(one.forecasts, two.forecasts)
    assert one.kept_inputs == two.kept_inputs


def test_the_block_and_later_days_never_reach_the_fit() -> None:
    frame, first = _history()
    before = _run(frame, first, first + timedelta(days=7))
    changed = frame.copy()
    changed.loc[changed["day"] >= first, "target"] = 1e9
    later = changed["day"] >= first + timedelta(days=7)
    changed.loc[later, list(COLUMNS)] = 1e9
    after = _run(changed, first, first + timedelta(days=7))
    assert before.kept_inputs == after.kept_inputs
    pd.testing.assert_frame_equal(before.forecasts, after.forecasts)


def test_the_model_is_fitted_on_the_days_that_end_the_day_before_the_block() -> None:
    frame = _frame(300)
    spec = LearSpec(TEST_MIN_DAYS + 5)
    first = FIRST + timedelta(days=290)
    end = first + timedelta(days=7)
    base = _run(frame, first, end, spec).forecasts

    def with_target_changed(day: date) -> pd.DataFrame:
        other = frame.copy()
        other.loc[other["day"] == day, "target"] += 500.0
        return _run(other, first, end, spec).forecasts

    # The window is the 255 days first-255 to first-1: the day before it is not used, its first is.
    pd.testing.assert_frame_equal(base, with_target_changed(first - timedelta(days=256)))
    assert not np.allclose(base["lear"], with_target_changed(first - timedelta(days=255))["lear"])
    assert not np.allclose(base["lear"], with_target_changed(first - timedelta(days=1))["lear"])


def test_a_day_with_a_nan_input_gets_the_fallback_and_is_not_a_training_day() -> None:
    frame, first = _history()
    broken = first + timedelta(days=2)
    frame.loc[(frame["day"] == broken) & (frame["slot"] == 1), "res_d7_h05"] = np.nan
    result = _run(frame, first, first + timedelta(days=7))
    assert result.fallback_days == [broken]
    day = result.forecasts[result.forecasts["day"] == broken]
    assert (day["lear"] == FALLBACK).all()
    assert (result.forecasts.loc[result.forecasts["day"] != broken, "lear"] != FALLBACK).all()
    # A broken day inside the training window leaves 1 day fewer.
    exact = _frame(TEST_MIN_DAYS + 14)
    start = FIRST + timedelta(days=TEST_MIN_DAYS)
    assert len(_run(exact, start, start + timedelta(days=7)).kept_inputs) == 1
    exact.loc[(exact["day"] == FIRST + timedelta(days=9)) & (exact["slot"] == 2), "target"] = np.nan
    with pytest.raises(TooFewTrainingDaysError, match="lear: 249 complete training days"):
        _run(exact, start, start + timedelta(days=7))


def test_too_few_training_days_raises_with_the_model_the_block_and_the_count(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(lear_module, "MIN_TRAIN_DAYS", MIN_TRAIN_DAYS)
    frame = _frame(270)
    first = FIRST + timedelta(days=260)
    with pytest.raises(TooFewTrainingDaysError) as raised:
        _run(frame, first, first + timedelta(days=7))
    message = str(raised.value)
    assert "lear: 260 complete training days" in message
    assert str(first) in message
    assert "at least 300 are needed" in message
    # LEAR has no rule about the days just before the block.
    assert "and one in" not in message
