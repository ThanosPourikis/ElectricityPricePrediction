"""The DDNN: the distribution, the ensemble, and the walk-forward on generated data.

The tests train for a few epochs with two members, so they are quick: the settings are named
constants and are patched down here, never in the code.
"""

import importlib.util
import json
import subprocess
import sys
from collections.abc import Iterator
from datetime import date, timedelta

import numpy as np
import numpy.typing as npt
import pandas as pd
import pytest

from epp.backtest.walk_forward import TooFewTrainingDaysError, WalkForwardResult, walk_forward
from epp.errors import EppError
from epp.features_lear import COLUMNS, DOW_COLUMNS
from epp.models import SPECS, ddnn, ddnn_net
from epp.models.ddnn import (
    DdnnSpec,
    TorchMissingError,
    TrainingDivergedError,
    johnson_su_quantile,
)
from epp.models.ridge import HISTORY_START
from epp.models.scaling import RobustAsinh, transform_inputs
from epp.slots import SLOTS_PER_DAY

Floats = npt.NDArray[np.float64]

FIRST = date(2025, 1, 1)
FALLBACK = 777.0
# The real minimum is 300 days, as for LEAR: fewer keep the tests quick.
TEST_MIN_DAYS = 120
WIDTH = len(COLUMNS)
# location, scale, skewness and tail weight of a Johnson SU distribution
PARAMS = (0.5, 1.5, -0.7, 1.2)


@pytest.fixture(autouse=True)
def _quick(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(ddnn, "MIN_TRAIN_DAYS", TEST_MIN_DAYS)
    monkeypatch.setattr(ddnn, "MEMBERS", 2)
    monkeypatch.setattr(ddnn_net, "MAX_EPOCHS", 80)
    monkeypatch.setattr(ddnn_net, "PATIENCE", 10)
    # The device is chosen once per process: choose it again for each test.
    ddnn_net.select_device.cache_clear()
    yield
    ddnn_net.select_device.cache_clear()


def _frame(days: int, seed: int = 0) -> pd.DataFrame:
    """Generated rows (96 a day): the price is 5 plus 20 times |the first factor| and a daily curve.

    The factor is centred, so a linear model cannot learn its absolute value.
    """
    rng = np.random.default_rng(seed)
    first = pd.Timestamp(FIRST, tz="UTC")
    stamps = [
        (FIRST + timedelta(days=n), first + pd.Timedelta(days=n, minutes=15 * s), s)
        for n in range(days)
        for s in range(SLOTS_PER_DAY)
    ]
    frame = pd.DataFrame(stamps, columns=["day", "ts_utc", "slot"])
    # Three daily factors drive the inputs, each seen by a third of the columns with a little noise.
    factors = rng.normal(0.0, 1.0, (days, 3))
    inputs = 100.0 + 30.0 * factors[:, np.arange(WIDTH) % 3] + rng.normal(0.0, 3.0, (days, WIDTH))
    inputs[:, -len(DOW_COLUMNS) :] = np.eye(len(DOW_COLUMNS))[np.arange(days) % len(DOW_COLUMNS)]
    frame = frame.join(
        pd.DataFrame(np.repeat(inputs, SLOTS_PER_DAY, axis=0), columns=list(COLUMNS))
    )
    swing = np.abs(frame["price_d1_h00"] - 100.0) / 30.0
    curve = 10.0 * np.sin(2 * np.pi * frame["slot"] / SLOTS_PER_DAY)
    frame["target"] = 5.0 + 20.0 * swing + curve + rng.normal(0.0, 1.0, len(frame))
    frame["fallback"] = FALLBACK
    return frame


def _run(
    frame: pd.DataFrame, first: date, end: date, spec: DdnnSpec | None = None
) -> WalkForwardResult:
    return walk_forward("ddnn", spec or DdnnSpec(730), frame, first, end)


def _history(days: int = TEST_MIN_DAYS + 10) -> tuple[pd.DataFrame, date]:
    """A frame of ``days`` history days and a block of 14 days after them."""
    return _frame(days + 14), FIRST + timedelta(days=days)


def test_the_variants_are_the_ones_of_the_plan() -> None:
    assert {"ddnn": DdnnSpec(730), "ddnn_long": DdnnSpec(1460)} == ddnn.SPECS
    assert SPECS["ddnn_long"] == DdnnSpec(1460)
    assert ddnn.MIN_TRAIN_DAYS != 300  # patched here; see the next test


def test_the_first_training_day_is_the_window_or_the_start_of_the_history() -> None:
    assert DdnnSpec(730).first_train_day(date(2026, 6, 1)) == date(2024, 6, 1)
    assert DdnnSpec(1460).first_train_day(date(2023, 6, 1)) == HISTORY_START


def test_the_fixed_settings_are_the_ones_of_the_plan_and_are_recorded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.undo()
    assert ddnn.MIN_TRAIN_DAYS == 300
    settings = ddnn.settings()
    assert settings["hidden"] == [256, 256]
    assert settings["dropout"] == 0.1
    assert settings["learning_rate"] == 1e-3
    assert settings["batch"] == 32
    assert settings["max_epochs"] == 1500
    assert settings["patience"] == 50
    assert settings["validation_share"] == 0.2
    assert settings["members"] == 4
    assert settings["seeds"] == [0, 1, 2, 3]
    assert settings["inputs"] == 247
    assert settings["device"] in ("cpu", "cuda")
    json.dumps(settings)


def test_the_closed_form_quantile_matches_samples_of_the_distribution() -> None:
    location, scale, skewness, tail = PARAMS
    # Johnson's definition: skewness + tail * asinh((x - location) / scale) is a standard normal.
    normal = np.random.default_rng(1).normal(size=400_000)
    sample = location + scale * np.sinh((normal - skewness) / tail)
    for level in (0.1, 0.5, 0.9):
        assert johnson_su_quantile(np.array(PARAMS), level) == pytest.approx(
            np.quantile(sample, level), abs=0.03
        )


def _density(x: Floats) -> Floats:
    """The Johnson SU density of ``PARAMS``, from its formula."""
    location, scale, skewness, tail = PARAMS
    u = (x - location) / scale
    z = skewness + tail * np.arcsinh(u)
    return np.asarray(
        tail / (scale * np.sqrt(2 * np.pi)) / np.sqrt(1 + u * u) * np.exp(-0.5 * z * z)
    )


def test_the_loss_is_the_log_density_of_the_distribution_whose_quantiles_are_used() -> None:
    import torch  # noqa: PLC0415

    grid = np.linspace(-8.0, 12.0, 400_001)
    for x in grid[::25_000]:
        loss = ddnn_net.nll(
            torch.tensor(PARAMS, dtype=torch.float64)[None, None, :],
            torch.tensor([[x]], dtype=torch.float64),
            torch.ones(1, 1, dtype=torch.float64),
        )
        assert float(torch.exp(-loss)) == pytest.approx(_density(x))
    cdf = np.concatenate([[0.0], np.cumsum((_density(grid)[1:] + _density(grid)[:-1]) / 2)])
    cdf *= grid[1] - grid[0]
    for level in (0.1, 0.5, 0.9):
        quantile = johnson_su_quantile(np.array(PARAMS), level)
        assert np.interp(quantile, grid, cdf) == pytest.approx(level, abs=1e-3)


def test_the_quantiles_are_ordered_and_the_median_is_the_point_forecast() -> None:
    frame, first = _history()
    result = _run(frame, first, first + timedelta(days=14))
    forecasts = result.forecasts
    assert (forecasts["ddnn_p10"] <= forecasts["ddnn"]).all()
    assert (forecasts["ddnn"] <= forecasts["ddnn_p90"]).all()
    assert (forecasts["ddnn_p10"] < forecasts["ddnn_p90"]).all()
    assert np.isfinite(forecasts[["ddnn", "ddnn_p10", "ddnn_p90"]].to_numpy()).all()
    assert result.penalties == []
    assert result.kept_inputs == []
    assert result.trees == []
    assert [block for block, _ in result.epochs] == [first, first + timedelta(days=7)]
    assert all(1 <= count <= 80 for _, count in result.epochs)


def test_a_nonlinear_pattern_is_learned_far_better_than_by_a_constant_or_a_linear_model() -> None:
    frame, first = _history()
    end = first + timedelta(days=7)
    result = _run(frame, first, end)
    block = frame.set_index("ts_utc").loc[result.forecasts["ts_utc"]]
    actual = block["target"].to_numpy()
    mae = np.abs(result.forecasts["ddnn"].to_numpy() - actual).mean()
    constant = np.abs(np.median(frame["target"]) - actual).mean()
    assert constant > 6.0
    assert mae < constant / 2
    # About 80% of the prices are between P10 and P90 (a few days of 96 values: a loose bound).
    inside = (actual >= result.forecasts["ddnn_p10"]) & (actual <= result.forecasts["ddnn_p90"])
    assert 0.5 < inside.mean() <= 1.0


def test_the_same_input_gives_the_same_forecast_bands_and_epochs() -> None:
    frame, first = _history()
    one = _run(frame, first, first + timedelta(days=14))
    two = _run(frame, first, first + timedelta(days=14))
    pd.testing.assert_frame_equal(one.forecasts, two.forecasts)
    assert one.epochs == two.epochs


def test_the_members_have_their_own_seeds() -> None:
    frame, first = _history()
    train = frame[frame["day"] < first]
    ensemble = ddnn.fit_ensemble(
        train[list(COLUMNS)].to_numpy(),
        train["target"].to_numpy(),
        train["slot"].to_numpy(),
        np.array([day.toordinal() for day in train["day"]]),
    )
    x = transform_inputs(ensemble.inputs, train[list(COLUMNS)].to_numpy()[:5])
    first_member, second_member = (network(x) for network in ensemble.networks)
    assert not np.allclose(first_member, second_member)
    assert len(ensemble.epochs) == 2


def test_the_block_and_later_days_never_reach_the_fit() -> None:
    frame, first = _history()
    before = _run(frame, first, first + timedelta(days=7))
    changed = frame.copy()
    changed.loc[changed["day"] >= first, "target"] = 1e9
    later = changed["day"] >= first + timedelta(days=7)
    changed.loc[later, list(COLUMNS)] = 1e9
    after = _run(changed, first, first + timedelta(days=7))
    assert before.epochs == after.epochs
    pd.testing.assert_frame_equal(before.forecasts, after.forecasts)


def test_the_model_is_fitted_on_the_days_that_end_the_day_before_the_block() -> None:
    frame = _frame(180)
    spec = DdnnSpec(TEST_MIN_DAYS + 5)
    first = FIRST + timedelta(days=170)
    end = first + timedelta(days=7)
    base = _run(frame, first, end, spec).forecasts

    def with_target_changed(day: date) -> pd.DataFrame:
        other = frame.copy()
        other.loc[other["day"] == day, "target"] += 500.0
        return _run(other, first, end, spec).forecasts

    # The window is the 125 days first-125 to first-1: the day before it is not used, its first is.
    pd.testing.assert_frame_equal(base, with_target_changed(first - timedelta(days=126)))
    assert not np.allclose(base["ddnn"], with_target_changed(first - timedelta(days=125))["ddnn"])
    assert not np.allclose(base["ddnn"], with_target_changed(first - timedelta(days=1))["ddnn"])


def test_a_day_with_a_nan_input_gets_the_fallback_with_no_band_and_is_not_a_training_day() -> None:
    frame, first = _history()
    broken = first + timedelta(days=2)
    frame.loc[(frame["day"] == broken) & (frame["slot"] == 1), "res_d7_h05"] = np.nan
    result = _run(frame, first, first + timedelta(days=7))
    assert result.fallback_days == [broken]
    forecasts = result.forecasts
    day = forecasts[forecasts["day"] == broken]
    assert (day["ddnn"] == FALLBACK).all()
    # ``add_bands`` fills these with the band of the EPF naive forecast.
    assert day[["ddnn_p10", "ddnn_p90"]].isna().all().all()
    rest = forecasts[forecasts["day"] != broken]
    assert (rest["ddnn"] != FALLBACK).all()
    assert rest[["ddnn_p10", "ddnn_p90"]].notna().all().all()


def test_too_few_training_days_raises_with_the_model_the_block_and_the_count(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ddnn, "MIN_TRAIN_DAYS", 300)
    frame = _frame(270)
    first = FIRST + timedelta(days=260)
    with pytest.raises(TooFewTrainingDaysError, match="ddnn: 260 complete training days"):
        _run(frame, first, first + timedelta(days=7))


def test_a_loss_that_is_not_a_number_is_an_error_not_a_forecast(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real = ddnn_net.nll
    monkeypatch.setattr(ddnn_net, "nll", lambda *args: real(*args) * float("nan"))
    frame, first = _history()
    with pytest.raises(
        TrainingDivergedError, match="the loss of the DDNN member with seed 0 is nan"
    ):
        _run(frame, first, first + timedelta(days=7))


def test_a_forecast_that_is_not_finite_is_an_error() -> None:
    inputs = RobustAsinh(np.zeros(WIDTH - len(DOW_COLUMNS)), np.ones(WIDTH - len(DOW_COLUMNS)))
    target = RobustAsinh(np.zeros(SLOTS_PER_DAY), np.ones(SLOTS_PER_DAY))
    # A tiny tail weight: the quantile is far beyond what the inverse transform can hold.
    huge = np.broadcast_to(np.array([0.0, 1.0, 5.0, 1e-3]), (3, SLOTS_PER_DAY, 4))
    ensemble = ddnn.Ensemble(inputs, target, (lambda _x: huge,), (1,))
    with pytest.raises(TrainingDivergedError, match="not a finite number"):
        ensemble.quantiles(np.zeros((3, WIDTH)), np.array([0, 1, 2]))


def test_the_day_matrix_handles_the_repeated_hour_and_the_missing_hour_of_a_clock_change() -> None:
    features = np.arange(5 * 3, dtype=np.float64).reshape(5, 3)
    # Day 7 has the slots 0, 1, 1 (a repeated hour) and 3, day 8 has no slot 2.
    slots = np.array([0, 1, 1, 3, 0])
    days = np.array([7, 7, 7, 7, 8])
    target = np.array([10.0, 20.0, 40.0, 30.0, 50.0])
    inputs, prices = ddnn._by_day(features, target, slots, days)
    np.testing.assert_array_equal(inputs, features[[0, 4]])
    assert prices.shape == (2, SLOTS_PER_DAY)
    assert prices[0, :4].tolist()[:2] == [10.0, 30.0]  # the mean of 20 and 40
    assert np.isnan(prices[0, 2])
    assert prices[0, 3] == 30.0
    assert prices[1, 0] == 50.0
    assert np.isnan(prices[1, 1:]).all()


def test_a_day_with_92_or_100_quarter_hours_is_trained_on_and_forecast_in_every_slot() -> None:
    frame = _frame(TEST_MIN_DAYS + 14)
    first = FIRST + timedelta(days=TEST_MIN_DAYS)
    # A spring day (the slots 8 to 11 do not exist) and an autumn day (the slots 12 to 15 occur
    # twice), both in the training days and in the block.
    springs = [FIRST + timedelta(days=30), first + timedelta(days=3)]
    autumns = [FIRST + timedelta(days=60), first + timedelta(days=5)]
    frame = frame[~(frame["day"].isin(springs) & frame["slot"].between(8, 11))]
    again = frame[frame["day"].isin(autumns) & frame["slot"].between(12, 15)]
    frame = pd.concat([frame, again]).sort_values(["day", "slot"], kind="stable")
    frame = frame.reset_index(drop=True)
    result = _run(frame, first, first + timedelta(days=7)).forecasts
    rows = result.groupby("day").size()
    assert [rows[day] for day in (springs[1], autumns[1], first)] == [92, 100, 96]
    assert np.isfinite(result[["ddnn", "ddnn_p10", "ddnn_p90"]].to_numpy()).all()
    # The two rows of a repeated slot (the rows 12 to 19 of the day) have the same forecast.
    twice = result[result["day"] == autumns[1]]["ddnn"].to_numpy()[12:20]
    np.testing.assert_array_equal(twice[0::2], twice[1::2])


def test_torch_is_not_imported_without_a_ddnn() -> None:
    code = (
        "import sys\n"
        "import epp.cli, epp.backtest.run, epp.models\n"
        "from epp.models import SPECS\n"
        "assert 'ddnn' in SPECS and 'ddnn_long' in SPECS\n"
        "assert 'torch' not in sys.modules, 'torch was imported'\n"
        "assert 'epp.models.ddnn_net' not in sys.modules\n"
    )
    done = subprocess.run(  # noqa: S603
        [sys.executable, "-I", "-c", code], capture_output=True, text=True, check=False
    )
    assert done.returncode == 0, done.stderr


def test_without_torch_a_ddnn_fails_with_a_clear_message(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(importlib.util, "find_spec", lambda _name: None)
    with pytest.raises(TorchMissingError, match=r"need torch.*make setup") as raised:
        ddnn.require_torch()
    assert isinstance(raised.value, EppError)
    with pytest.raises(TorchMissingError):
        ddnn.fit_ensemble(
            np.zeros((1, 1)), np.zeros(1), np.zeros(1, dtype=int), np.zeros(1, dtype=int)
        )
    with pytest.raises(TorchMissingError):
        ddnn.settings()


def test_the_device_is_the_cpu_unless_the_setting_asks_for_cuda_and_there_is_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import torch  # noqa: PLC0415

    assert ddnn_net.select_device() == "cpu"
    monkeypatch.setenv("EPP_DDNN_DEVICE", "cuda")
    monkeypatch.setattr(torch.cuda, "is_available", lambda: False)
    ddnn_net.select_device.cache_clear()
    with pytest.raises(ddnn.DeviceError, match=r"make setup TORCH=gpu"):
        ddnn_net.select_device()
    monkeypatch.setattr(torch.cuda, "is_available", lambda: True)
    ddnn_net.select_device.cache_clear()
    assert ddnn_net.select_device() == "cuda"
