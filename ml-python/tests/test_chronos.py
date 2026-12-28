"""Chronos-2: the context, the covariates, the quantiles, the fallback and the loading of weights.

The unit tests use a small fake pipeline (``fake_chronos``), so they need no weights and no
network. One test uses the real weights and runs only when they are in
``EPP_DATA_DIR/huggingface``.
"""

import importlib.util
import json
import os
import subprocess
import sys
import types
from datetime import date, timedelta
from pathlib import Path
from typing import override

import httpx2
import numpy as np
import pandas as pd
import pytest
from fake_chronos import FakePipeline

from epp.backtest.walk_forward import TooFewTrainingDaysError, WalkForwardResult, walk_forward
from epp.errors import EppError, WeightsLoadError
from epp.features import PRICE_COLUMNS, feature_columns
from epp.models import SPECS, chronos
from epp.models.chronos import ChronosMissingError, ChronosOutputError, ChronosSpec
from epp.models.ddnn import DeviceError
from epp.timegrid import MARKET_TZ, day_bounds

SPEC = SPECS["chronos"]
ALL = feature_columns(["base"])
COLUMNS = [column for column in ALL if column not in PRICE_COLUMNS]
FALLBACK = 777.0
STEP = pd.Timedelta(minutes=15)
# A normal day, the spring clock change (92 quarter-hours) and the autumn one (100).
DAYS = [date(2025, 6, 11), date(2025, 3, 30), date(2025, 10, 26)]


@pytest.fixture
def pipeline(monkeypatch: pytest.MonkeyPatch) -> FakePipeline:
    fake = FakePipeline()
    monkeypatch.setattr(chronos, "load_pipeline", lambda: fake)
    return fake


def _frame(first: date, days: int, seed: int = 0) -> pd.DataFrame:
    """Generated rows for the real quarter-hours of ``days`` Brussels days from ``first``.

    ``target`` and ``load_forecast`` count the quarter-hours from the start of the frame, so the
    context a model was given can be read off them.
    """
    rng = np.random.default_rng(seed)
    rows: list[tuple[date, pd.Timestamp, int]] = []
    for n in range(days):
        day = first + timedelta(days=n)
        start, end = day_bounds(day, MARKET_TZ)
        steps = int((end - start) / STEP)
        rows.extend((day, pd.Timestamp(start) + s * STEP, s) for s in range(steps))
    frame = pd.DataFrame(rows, columns=["day", "ts_utc", "slot"])
    for column in ALL:
        frame[column] = rng.normal(0.0, 1.0, len(frame))
    quarter = ((frame["ts_utc"] - frame["ts_utc"].iloc[0]) / STEP).to_numpy()
    frame["target"] = quarter
    frame["load_forecast"] = quarter
    frame["fallback"] = FALLBACK
    return frame


def _run(frame: pd.DataFrame, first: date, end: date) -> WalkForwardResult:
    return walk_forward("chronos", SPEC, frame, first, end)


def _block(days: int = 4) -> tuple[pd.DataFrame, date]:
    """A frame with the history the variant asks for, and ``days`` days after it."""
    first = date(2025, 6, 11)
    return _frame(SPEC.first_train_day(first), chronos.HISTORY_DAYS + days), first


def test_the_variant_is_chronos_on_the_base_group_and_asks_for_85_days_of_history() -> None:
    assert {"chronos": ChronosSpec(("base",))} == chronos.SPECS
    assert SPECS["chronos"] == ChronosSpec(("base",))
    assert chronos.CONTEXT == 8064 == 84 * 96
    assert SPEC.first_train_day(date(2025, 6, 11)) == date(2025, 3, 18)


def test_the_weights_are_pinned_to_the_commit_that_added_them() -> None:
    assert chronos.MODEL == "amazon/chronos-2"
    assert chronos.REVISION == "95a9710e2596287d08352589f42634fa5abdf0a7"
    assert date(2025, 10, 30) == chronos.WEIGHTS_PUBLISHED
    assert chronos.LICENCE == "Apache-2.0"


@pytest.mark.parametrize("day", DAYS, ids=str)
def test_the_context_is_the_8064_quarter_hours_before_the_day_also_on_clock_changes(
    pipeline: FakePipeline, day: date
) -> None:
    frame = _frame(SPEC.first_train_day(day), chronos.HISTORY_DAYS + 1)
    result = _run(frame, day, day + timedelta(days=1))
    (call,) = pipeline.calls
    mine = np.flatnonzero(frame["day"] == day)
    first, last = int(mine[0]), int(mine[-1]) + 1
    assert len(mine) == {date(2025, 3, 30): 92, date(2025, 10, 26): 100}.get(day, 96)
    assert call.steps == len(mine) == len(result.forecasts)
    assert call.context_length == chronos.CONTEXT
    assert len(call.target) == chronos.CONTEXT
    # The last quarter-hour of the context is the one before the day starts, and none is skipped.
    assert frame["ts_utc"].iloc[first] == pd.Timestamp(day_bounds(day, MARKET_TZ)[0])
    assert call.target[-1] == frame["target"].iloc[first] - 1
    assert (np.diff(call.target) == 1).all()
    np.testing.assert_array_equal(call.target, frame["target"].iloc[first - 8064 : first])
    for name in COLUMNS:
        np.testing.assert_allclose(call.past[name], frame[name].iloc[first - 8064 : first])
        np.testing.assert_allclose(call.known[name], frame[name].iloc[first:last])


def test_the_covariates_are_the_base_columns_without_the_prices() -> None:
    assert [
        "load_forecast",
        "res_forecast",
        "net_load",
        *[f"weekday_{n}" for n in range(7)],
        "holiday",
        "doy_sin",
        "doy_cos",
    ] == COLUMNS


def test_the_pipeline_gets_the_covariates_as_past_and_known_values_and_the_three_quantiles(
    pipeline: FakePipeline,
) -> None:
    frame, first = _block()
    _run(frame, first, first + timedelta(days=1))
    (call,) = pipeline.calls
    assert list(call.past) == COLUMNS
    assert list(call.known) == COLUMNS
    assert not any(name.startswith("price_") for name in call.past)
    assert call.quantile_levels == [0.1, 0.5, 0.9]
    assert call.steps == 96


def test_the_forecast_is_the_median_with_the_sorted_quantiles_as_its_own_band(
    pipeline: FakePipeline,
) -> None:
    frame, first = _block()
    result = _run(frame, first, first + timedelta(days=1))
    forecasts = result.forecasts
    assert list(forecasts.columns) == ["day", "ts_utc", "chronos", "chronos_p10", "chronos_p90"]
    # The fake returns the quantiles in the order high, median, low.
    assert (forecasts["chronos"] - forecasts["chronos_p10"] == 1.0).all()
    assert (forecasts["chronos_p90"] - forecasts["chronos"] == 1.0).all()
    assert len(pipeline.calls) == 1


def test_each_day_is_forecast_on_its_own_and_nothing_is_trained(pipeline: FakePipeline) -> None:
    frame, first = _block(days=10)
    result = _run(frame, first, first + timedelta(days=10))
    assert len(pipeline.calls) == 10
    assert result.forecasts["day"].nunique() == 10
    starts = [call.target[0] for call in pipeline.calls]
    assert np.diff(starts).tolist() == [96.0] * 9
    assert (result.training_days, result.penalties, result.kept_inputs) == ([], [], [])
    assert (result.trees, result.epochs, result.fallback_days) == ([], [], [])


def test_a_missing_price_or_covariate_in_the_context_is_passed_as_nan(
    pipeline: FakePipeline,
) -> None:
    frame, first = _block()
    day_start = int(np.flatnonzero(frame["day"] == first)[0])
    frame.loc[day_start - 5, "target"] = np.nan
    frame.loc[day_start - 3000 : day_start - 2990, "res_forecast"] = np.nan
    result = _run(frame, first, first + timedelta(days=1))
    (call,) = pipeline.calls
    assert np.flatnonzero(np.isnan(call.target)).tolist() == [chronos.CONTEXT - 5]
    assert np.isnan(call.past["res_forecast"]).sum() == 11
    assert not np.isnan(call.known["res_forecast"]).any()
    assert result.fallback_days == []
    assert np.isfinite(result.forecasts["chronos"]).all()


def test_a_day_with_a_missing_covariate_falls_back_without_a_call_and_without_a_band(
    pipeline: FakePipeline,
) -> None:
    frame, first = _block()
    broken = first + timedelta(days=1)
    frame.loc[(frame["day"] == broken) & (frame["slot"] == 7), "net_load"] = np.nan
    result = _run(frame, first, first + timedelta(days=4))
    assert result.fallback_days == [broken]
    assert len(pipeline.calls) == 3
    forecasts = result.forecasts
    day = forecasts[forecasts["day"] == broken]
    assert (day["chronos"] == FALLBACK).all()
    assert day[["chronos_p10", "chronos_p90"]].isna().all().all()
    rest = forecasts[forecasts["day"] != broken]
    assert (rest["chronos"] != FALLBACK).all()
    assert rest[["chronos_p10", "chronos_p90"]].notna().all().all()


def test_a_missing_input_of_another_variant_is_not_a_fallback(pipeline: FakePipeline) -> None:
    frame, first = _block()
    frame.loc[frame["day"] == first, "price_d1"] = np.nan
    assert _run(frame, first, first + timedelta(days=2)).fallback_days == []
    assert len(pipeline.calls) == 2


def test_exactly_84_days_of_history_are_enough_and_fewer_raise(pipeline: FakePipeline) -> None:
    first = date(2025, 8, 1)  # no clock change in the 84 days before
    enough = _frame(first - timedelta(days=84), 85)
    assert (enough["day"] < first).sum() == chronos.CONTEXT
    _run(enough, first, first + timedelta(days=1))
    assert len(pipeline.calls) == 1
    short = _frame(first - timedelta(days=83), 84)
    with pytest.raises(
        TooFewTrainingDaysError, match=r"chronos: 7968 quarter-hours.*8064"
    ) as raised:
        _run(short, first, first + timedelta(days=1))
    assert isinstance(raised.value, EppError)
    assert len(pipeline.calls) == 1


@pytest.mark.parametrize("day", [date(2025, 4, 20), date(2025, 11, 20)], ids=str)
def test_85_days_hold_a_context_whatever_the_clock_changes_and_84_may_not(
    pipeline: FakePipeline, day: date
) -> None:
    _run(_frame(SPEC.first_train_day(day), chronos.HISTORY_DAYS + 1), day, day + timedelta(days=1))
    assert len(pipeline.calls) == 1
    if day.month == 4:  # the spring change is inside the 84 days before: 4 quarter-hours fewer
        with pytest.raises(TooFewTrainingDaysError, match="8060 quarter-hours"):
            _run(_frame(day - timedelta(days=84), 85), day, day + timedelta(days=1))


def test_a_forecast_that_is_not_a_number_is_an_error() -> None:
    class Broken(FakePipeline):
        @override
        def predict_quantiles(
            self,
            inputs: list[chronos.Item],
            prediction_length: int,
            quantile_levels: list[float],
            context_length: int,
        ) -> tuple[list[chronos.Floats], None]:
            quantiles, _ = super().predict_quantiles(
                inputs, prediction_length, quantile_levels, context_length
            )
            quantiles[0][0, 3, 1] = np.nan
            return quantiles, None

    frame, first = _block()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(chronos, "load_pipeline", Broken)
        with pytest.raises(ChronosOutputError, match="not a finite number"):
            _run(frame, first, first + timedelta(days=1))


def test_the_record_has_the_weights_the_context_and_the_device(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = chronos.settings()
    assert settings["model"] == "amazon/chronos-2"
    assert settings["revision"] == chronos.REVISION
    assert settings["context_length"] == 8064
    assert settings["weights_published"] == "2025-10-30"
    assert settings["licence"] == "Apache-2.0"
    assert settings["dtype"] == "float32"
    assert settings["device"] == "cpu"
    assert settings["package_version"]
    json.dumps(settings)
    monkeypatch.setenv("EPP_PRETRAINED_DEVICE", "cuda")
    assert chronos.settings()["device"] == "cuda"


def _stub_the_package(monkeypatch: pytest.MonkeyPatch, pipeline: type) -> None:
    """Replace the chronos package, so the loader does not import it (and transformers)."""
    monkeypatch.setitem(sys.modules, "chronos", types.SimpleNamespace(Chronos2Pipeline=pipeline))
    monkeypatch.setattr(chronos, "require_chronos", lambda: None)


def test_the_loader_downloads_once_pinned_without_a_token_and_loads_only_that_folder(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import huggingface_hub  # noqa: PLC0415
    import torch  # noqa: PLC0415

    loaded_from: list[dict[str, object]] = []
    downloads: list[dict[str, object]] = []

    class Loaded:
        @staticmethod
        def from_pretrained(folder: Path, **kwargs: object) -> str:
            loaded_from.append({"folder": folder, **kwargs})
            return "pipeline"

    def download(repo: str, **kwargs: object) -> None:
        downloads.append({"repo": repo, **kwargs})
        folder = chronos.weights_file().parent
        folder.mkdir(parents=True)
        for name in chronos.FILES:
            (folder / name).touch()

    _stub_the_package(monkeypatch, Loaded)
    monkeypatch.setattr(huggingface_hub, "snapshot_download", download)
    monkeypatch.setenv("EPP_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("HF_HUB_DISABLE_TELEMETRY", "0")
    for _ in range(2):
        chronos.load_pipeline.cache_clear()
        loaded: object = chronos.load_pipeline()
        assert loaded == "pipeline"
    chronos.load_pipeline.cache_clear()
    assert os.environ["HF_HUB_DISABLE_TELEMETRY"] == "1"
    assert downloads == [
        {
            "repo": "amazon/chronos-2",
            "revision": chronos.REVISION,
            "allow_patterns": ["config.json", "model.safetensors"],
            "cache_dir": tmp_path / "huggingface",
            "token": False,
        }
    ]
    folder = tmp_path / "huggingface" / "models--amazon--chronos-2" / "snapshots" / chronos.REVISION
    # A folder on disk: nothing of the repository's main branch can be looked up for it.
    expected = {
        "folder": folder,
        "local_files_only": True,
        "device_map": "cpu",
        "dtype": torch.float32,
    }
    assert loaded_from == [expected, expected]


@pytest.mark.parametrize(
    "error",
    [OSError("no network"), httpx2.RemoteProtocolError("peer closed connection")],
    ids=["os", "http"],
)
def test_weights_that_cannot_be_loaded_are_an_epp_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, error: Exception
) -> None:
    class Broken:
        @staticmethod
        def from_pretrained(_name: str, **_kwargs: object) -> str:
            raise error

    _stub_the_package(monkeypatch, Broken)
    monkeypatch.setenv("EPP_DATA_DIR", str(tmp_path))
    folder = chronos.weights_file().parent
    folder.mkdir(parents=True)
    for name in chronos.FILES:
        (folder / name).touch()
    chronos.load_pipeline.cache_clear()
    expected = f"cannot load Chronos-2: {type(error).__name__}: {error}"
    with pytest.raises(WeightsLoadError, match=expected):
        chronos.load_pipeline()


def test_cuda_without_a_gpu_is_an_error_that_names_the_gpu_build(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import torch  # noqa: PLC0415

    _stub_the_package(monkeypatch, object)
    monkeypatch.setenv("EPP_PRETRAINED_DEVICE", "cuda")
    monkeypatch.setattr(torch.cuda, "is_available", lambda: False)
    chronos.load_pipeline.cache_clear()
    with pytest.raises(DeviceError, match=r"EPP_PRETRAINED_DEVICE=cuda.*make setup TORCH=gpu"):
        chronos.load_pipeline()
    chronos.load_pipeline.cache_clear()


def test_without_the_package_the_model_fails_with_a_clear_message(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(importlib.util, "find_spec", lambda _name: None)
    with pytest.raises(ChronosMissingError, match=r"needs chronos-forecasting.*make setup"):
        chronos.require_chronos()
    with pytest.raises(ChronosMissingError):
        chronos.settings()
    chronos.load_pipeline.cache_clear()
    with pytest.raises(ChronosMissingError):
        chronos.load_pipeline()


def test_the_cli_and_the_backtest_never_import_chronos_or_torch() -> None:
    code = (
        "import sys\n"
        "import epp.cli, epp.backtest.run, epp.models\n"
        "from epp.models import SPECS\n"
        "assert 'chronos' in SPECS\n"
        "for name in ('torch', 'chronos', 'transformers', 'huggingface_hub'):\n"
        "    assert name not in sys.modules, name + ' was imported'\n"
    )
    done = subprocess.run(  # noqa: S603
        [sys.executable, "-I", "-c", code], capture_output=True, text=True, check=False
    )
    assert done.returncode == 0, done.stderr


# The real weights, if they were downloaded to the folder of the data (the first backtest with
# chronos does it): ``EPP_DATA_DIR`` as it is set when the tests are collected.
_DATA = Path(os.environ.get("EPP_DATA_DIR", "data")).resolve()
_WEIGHTS = (
    _DATA
    / "huggingface"
    / "models--amazon--chronos-2"
    / "snapshots"
    / chronos.REVISION
    / "model.safetensors"
)


@pytest.mark.skipif(
    not _WEIGHTS.exists(),
    reason=f"the Chronos-2 weights are not in {_WEIGHTS.parent}: "
    "run `make backtest MODELS=chronos` once, or set EPP_DATA_DIR to a folder that has them",
)
# Importing transformers on Python 3.15 warns once, from the compiled code of one of its
# dependencies, and warnings are errors here.
@pytest.mark.filterwarnings(r"ignore:type builtins\..* has multiple Py_tp_repr:DeprecationWarning")
# torch looks up the source of its custom operators through every loaded module, and the deprecated
# module alias of tabpfn warns when it is touched, which happens if the TabPFN-2 test ran first.
@pytest.mark.filterwarnings(r"ignore:Importing from 'tabpfn.model.loading':DeprecationWarning")
def test_the_real_weights_forecast_a_daily_pattern_offline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("EPP_DATA_DIR", str(_DATA))
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    chronos.load_pipeline.cache_clear()
    quarter = np.arange(chronos.CONTEXT + 96)
    pattern = 100.0 + 30.0 * np.sin(2 * np.pi * quarter / 96)
    covariates = np.column_stack([pattern * 2.0, np.cos(2 * np.pi * quarter / 96)])
    target = pattern[: chronos.CONTEXT].copy()
    target[[10, 4000]] = np.nan  # a missing price is a masked value
    try:
        found = chronos.forecast_day(
            chronos.load_pipeline(),
            covariates[: chronos.CONTEXT],
            target,
            covariates[chronos.CONTEXT :],
            ["double", "cosine"],
        )
    finally:
        chronos.load_pipeline.cache_clear()
    assert found.shape == (96, 3)
    assert np.isfinite(found).all()
    assert (np.diff(found, axis=1) >= 0).all()
    assert np.abs(found[:, 1] - pattern[chronos.CONTEXT :]).mean() < 10.0
    assert (found[:, 2] - found[:, 0] > 0).all()
