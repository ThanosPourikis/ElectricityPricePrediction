"""The Ridge variants and the scaler that is fitted inside the pipeline."""

from datetime import date

import numpy as np
import pytest

from epp.features import GROUPS
from epp.models.ridge import HISTORY_START, SPECS, RidgeSpec, fit_hours, predict_hours


def test_the_variants_are_the_ones_of_the_plan() -> None:
    expected = {
        "ridge": RidgeSpec(("base",), 365),
        "ridge_long": RidgeSpec(("base",), None),
        "ridge_weather": RidgeSpec(("base", "weather"), 365),
        "ridge_henex": RidgeSpec(("base", "henex"), 365),
        "ridge_requirements": RidgeSpec(("base", "requirements"), 365),
        "ridge_availability": RidgeSpec(("base", "availability"), 365),
        "ridge_full": RidgeSpec(tuple(GROUPS), 365),
    }
    assert expected == SPECS


def test_the_first_training_day_is_the_window_or_the_start_of_the_history() -> None:
    assert SPECS["ridge"].first_train_day(date(2025, 6, 11)) == date(2024, 6, 11)
    assert SPECS["ridge_long"].first_train_day(date(2025, 6, 11)) == HISTORY_START
    assert SPECS["ridge"].first_train_day(date(2021, 3, 1)) == HISTORY_START


def _data(rows: int, seed: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    rng = np.random.default_rng(seed)
    features = rng.normal(50.0, 10.0, (rows, 3))
    target = features @ np.array([1.0, -2.0, 0.5]) + rng.normal(0.0, 1.0, rows)
    slots = np.arange(rows) % 96
    return features, target, slots


def test_the_scaler_of_an_hour_is_fitted_on_the_training_rows_only() -> None:
    features, target, slots = _data(960, 1)
    train = slice(0, 480)
    models = fit_hours(features[train], target[train], slots[train], 10.0)
    assert sorted(models) == list(range(24))
    for hour, model in models.items():
        rows = features[train][slots[train] // 4 == hour]
        scaler = model.steps[0][1]
        np.testing.assert_allclose(scaler.mean_, rows.mean(axis=0))
        np.testing.assert_allclose(scaler.scale_, rows.std(axis=0))


def test_rows_after_the_training_rows_cannot_change_the_fitted_model() -> None:
    features, target, slots = _data(960, 2)
    train = slice(0, 480)
    before = fit_hours(features[train], target[train], slots[train], 10.0)
    # Extreme values after the training rows exist, but are not given to the fit.
    features[480:], target[480:] = 1e9, -1e9
    after = fit_hours(features[train], target[train], slots[train], 10.0)
    probe = np.array([[40.0, 55.0, 61.0]] * 96)
    np.testing.assert_array_equal(
        predict_hours(before, probe, np.arange(96)), predict_hours(after, probe, np.arange(96))
    )


def test_each_hour_has_its_own_model() -> None:
    rng = np.random.default_rng(3)
    features = rng.normal(0.0, 1.0, (960, 1))
    slots = np.arange(960) % 96
    # The target is the feature in even hours and its negative in odd hours.
    sign = np.where((slots // 4) % 2 == 0, 1.0, -1.0)
    models = fit_hours(features, features[:, 0] * sign, slots, 0.1)
    forecast = predict_hours(models, np.ones((96, 1)), np.arange(96))
    np.testing.assert_allclose(
        forecast, np.where((np.arange(96) // 4) % 2 == 0, 1.0, -1.0), atol=0.05
    )


def test_the_penalty_shrinks_the_fit() -> None:
    features, target, slots = _data(960, 4)
    small = predict_hours(fit_hours(features, target, slots, 0.1), features, slots)
    large = predict_hours(fit_hours(features, target, slots, 1e6), features, slots)
    assert np.std(large) < np.std(small)
    with pytest.raises(KeyError):
        predict_hours(fit_hours(features[:4], target[:4], slots[:4], 1.0), features, slots)
