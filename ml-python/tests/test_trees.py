"""The XGBoost and LightGBM variants in the walk-forward: repeatable, no peeking, nonlinear."""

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
from epp.features import GROUPS, feature_columns
from epp.models import SPECS, trees
from epp.models.ridge import HISTORY_START, RidgeSpec
from epp.models.trees import TreeSpec

FIRST = date(2025, 3, 1)
COLUMNS = feature_columns(["base"])
FALLBACK = 777.0
LIBRARIES: list[trees.Library] = ["xgboost", "lightgbm"]


@pytest.fixture(autouse=True)
def _few_trees(monkeypatch: pytest.MonkeyPatch) -> None:
    """Search up to 150 trees, not 2000: the search is the same, the tests are quicker."""
    monkeypatch.setattr(trees, "MAX_TREES", 150)


def _frame(days: int, seed: int = 0) -> pd.DataFrame:
    """Generated rows (96 a day): the target is 20 times the product of the signs of two features.

    A linear model cannot learn that: it is 0 on average along each feature alone.
    """
    rng = np.random.default_rng(seed)
    stamps = [
        (
            FIRST + timedelta(days=n),
            pd.Timestamp(FIRST + timedelta(days=n), tz="UTC") + pd.Timedelta(minutes=15 * s),
            s,
        )
        for n in range(days)
        for s in range(96)
    ]
    frame = pd.DataFrame(stamps, columns=["day", "ts_utc", "slot"])
    frame["available_at"] = frame["ts_utc"]
    for column in COLUMNS:
        frame[column] = rng.normal(0.0, 1.0, len(frame))
    frame["target"] = 20.0 * np.sign(frame["price_d1"]) * np.sign(
        frame["load_forecast"]
    ) + rng.normal(0.0, 1.0, len(frame))
    frame["fallback"] = FALLBACK
    return frame


def _run(
    name: str, frame: pd.DataFrame, first: date, end: date, spec: TreeSpec | None = None
) -> WalkForwardResult:
    return walk_forward(name, spec or SPECS[name], frame, first, end)


def _history(days: int = 120) -> tuple[pd.DataFrame, date]:
    """A frame of ``days`` history days and a block of 14 days after them."""
    return _frame(days + 14), FIRST + timedelta(days=days)


def test_the_variants_are_the_ones_of_the_plan() -> None:
    full = tuple(GROUPS)
    expected = {
        f"{library}{suffix}": TreeSpec(library, groups, 730)
        for library in LIBRARIES
        for suffix, groups in (("", ("base",)), ("_henex", ("base", "henex")), ("_full", full))
    }
    assert {name: spec for name, spec in SPECS.items() if isinstance(spec, TreeSpec)} == expected


def test_the_first_training_day_is_the_window_or_the_start_of_the_history() -> None:
    assert SPECS["xgboost"].first_train_day(date(2026, 6, 1)) == date(2024, 6, 1)
    assert SPECS["lightgbm"].first_train_day(date(2021, 3, 1)) == HISTORY_START


def test_the_slot_of_the_day_is_an_input() -> None:
    rng = np.random.default_rng(3)
    features = rng.normal(0.0, 1.0, (2880, 2))
    slots = np.arange(2880) % 96
    early = np.arange(2880) >= 2400
    for library in LIBRARIES:
        forest = trees.fit_forest(library, features, slots.astype(np.float64), slots, early)
        assert np.abs(forest.predict(features, slots) - slots).mean() < 1.0


@pytest.mark.parametrize("name", LIBRARIES)
def test_a_nonlinear_pattern_is_learned_far_better_than_by_ridge(name: str) -> None:
    frame, first = _history()
    end = first + timedelta(days=7)
    forest = _run(name, frame, first, end)
    ridge = walk_forward("ridge", RidgeSpec(("base",), 730), frame, first, end)
    actual = frame.set_index("ts_utc")["target"].reindex(forest.forecasts["ts_utc"]).to_numpy()
    tree_mae = np.abs(forest.forecasts[name].to_numpy() - actual).mean()
    ridge_mae = np.abs(ridge.forecasts["ridge"].to_numpy() - actual).mean()
    assert ridge_mae > 15.0
    assert tree_mae < ridge_mae / 3
    assert forest.penalties == []
    assert forest.kept_inputs == []


@pytest.mark.parametrize("name", LIBRARIES)
def test_the_same_input_gives_the_same_forecast_and_trees(name: str) -> None:
    frame, first = _history()
    one = _run(name, frame, first, first + timedelta(days=14))
    two = _run(name, frame, first, first + timedelta(days=14))
    pd.testing.assert_frame_equal(one.forecasts, two.forecasts)
    assert one.trees == two.trees
    assert [block for block, _ in one.trees] == [first, first + timedelta(days=7)]


@pytest.mark.parametrize("name", LIBRARIES)
def test_the_block_and_later_days_never_reach_the_fit_or_the_number_of_trees(name: str) -> None:
    frame, first = _history()
    before = _run(name, frame, first, first + timedelta(days=7))
    changed = frame.copy()
    after_block = changed["day"] >= first
    changed.loc[after_block, "target"] = changed.loc[after_block, "target"] * -1e6 + 1e9
    later = changed["day"] >= first + timedelta(days=7)
    changed.loc[later, COLUMNS] = 1e9
    after = _run(name, changed, first, first + timedelta(days=7))
    assert before.trees == after.trees
    pd.testing.assert_frame_equal(before.forecasts, after.forecasts)


@pytest.mark.parametrize("name", LIBRARIES)
def test_the_number_of_trees_is_chosen_on_the_28_days_before_the_block(name: str) -> None:
    frame, first = _history()
    end = first + timedelta(days=7)
    chosen = _run(name, frame, first, end).trees[0][1]
    # Pure noise in the 28 days: no tree helps there, so the search stops at once.
    noisy = frame.copy()
    tune = (noisy["day"] >= first - timedelta(days=TUNE_DAYS)) & (noisy["day"] < first)
    noisy.loc[tune, "target"] = np.random.default_rng(9).normal(0.0, 30.0, int(tune.sum()))
    assert chosen > 100
    assert _run(name, noisy, first, end).trees[0][1] < chosen / 2


@pytest.mark.parametrize("name", LIBRARIES)
def test_a_search_that_reaches_the_upper_limit_shows_it(
    name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(trees, "MAX_TREES", 20)
    frame, first = _history()
    result = _run(name, frame, first, first + timedelta(days=14))
    assert [count for _, count in result.trees] == [20, 20]


@pytest.mark.parametrize("name", LIBRARIES)
def test_the_model_is_fitted_on_the_days_that_end_the_day_before_the_block(name: str) -> None:
    frame = _frame(180)
    spec = TreeSpec(trees.SPECS[name].library, ("base",), 100)
    first = FIRST + timedelta(days=150)
    end = first + timedelta(days=7)
    base = _run(name, frame, first, end, spec).forecasts

    def with_target_changed(day: date) -> pd.DataFrame:
        other = frame.copy()
        other.loc[other["day"] == day, "target"] += 500.0
        return _run(name, other, first, end, spec).forecasts

    pd.testing.assert_frame_equal(base, with_target_changed(first - timedelta(days=101)))
    assert not np.allclose(base[name], with_target_changed(first - timedelta(days=100))[name])
    assert not np.allclose(base[name], with_target_changed(first - timedelta(days=1))[name])


@pytest.mark.parametrize("name", LIBRARIES)
def test_a_day_with_a_nan_feature_gets_the_fallback_and_is_counted(name: str) -> None:
    frame, first = _history()
    broken = first + timedelta(days=2)
    frame.loc[(frame["day"] == broken) & (frame["slot"] == 40), "res_forecast"] = np.nan
    result = _run(name, frame, first, first + timedelta(days=7))
    assert result.fallback_days == [broken]
    day = result.forecasts[result.forecasts["day"] == broken]
    assert (day[name] == FALLBACK).all()
    assert (result.forecasts.loc[result.forecasts["day"] != broken, name] != FALLBACK).all()


@pytest.mark.parametrize("name", LIBRARIES)
def test_fewer_than_the_minimum_of_complete_training_days_raises(name: str) -> None:
    frame = _frame(MIN_TRAIN_DAYS + 7)
    first = FIRST + timedelta(days=MIN_TRAIN_DAYS)
    assert len(_run(name, frame, first, first + timedelta(days=7)).trees) == 1
    frame.loc[(frame["day"] == FIRST + timedelta(days=10)) & (frame["slot"] == 3), "target"] = (
        np.nan
    )
    with pytest.raises(TooFewTrainingDaysError, match=f"{name}: 89 complete training days"):
        _run(name, frame, first, first + timedelta(days=7))


@pytest.mark.parametrize("name", LIBRARIES)
def test_no_complete_day_in_the_last_28_days_raises_too(name: str) -> None:
    frame = _frame(200)
    first = FIRST + timedelta(days=190)
    gap = (frame["day"] >= first - timedelta(days=TUNE_DAYS)) & (frame["day"] < first)
    frame.loc[gap & (frame["slot"] == 0), "target"] = np.nan
    with pytest.raises(TooFewTrainingDaysError, match=name):
        _run(name, frame, first, first + timedelta(days=7))
