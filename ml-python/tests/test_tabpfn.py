"""TabPFN-2: the context, the inputs, the quantiles, the fallback and the loading of the weights.

The unit tests use a small fake regressor (``fake_tabpfn``), so they need no weights and no
network. One test uses the real weights and runs only when they are in
``EPP_DATA_DIR/huggingface``.
"""

import hashlib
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
import numpy.typing as npt
import pandas as pd
import pytest
from fake_tabpfn import FakeRegressor

from epp.backtest.walk_forward import (
    MIN_TRAIN_DAYS,
    TooFewTrainingDaysError,
    WalkForwardResult,
    walk_forward,
)
from epp.errors import WeightsLoadError
from epp.features import feature_columns
from epp.models import SPECS, ridge, tabpfn
from epp.models.ddnn import DeviceError
from epp.models.tabpfn import (
    TabpfnMissingError,
    TabpfnOutputError,
    TabpfnSpec,
    TabpfnWeightsError,
)
from epp.timegrid import MARKET_TZ, day_bounds

SPEC = SPECS["tabpfn"]
COLUMNS = feature_columns(["base"])
FALLBACK = 777.0
STEP = pd.Timedelta(minutes=15)
# A normal day, the spring clock change (92 quarter-hours) and the autumn one (100).
DAYS = [date(2025, 6, 11), date(2025, 3, 30), date(2025, 10, 26)]


@pytest.fixture
def regressor(monkeypatch: pytest.MonkeyPatch) -> FakeRegressor:
    fake = FakeRegressor()
    monkeypatch.setattr(tabpfn, "load_regressor", lambda: fake)
    return fake


def _frame(first: date, days: int, seed: int = 0) -> pd.DataFrame:
    """Generated rows for the real quarter-hours of ``days`` Brussels days from ``first``.

    ``target`` is the number of the row, so the context a model was given can be read off it.
    """
    rng = np.random.default_rng(seed)
    rows: list[tuple[date, pd.Timestamp, int]] = []
    for n in range(days):
        day = first + timedelta(days=n)
        start, end = day_bounds(day, MARKET_TZ)
        steps = int((end - start) / STEP)
        rows.extend((day, pd.Timestamp(start) + s * STEP, s) for s in range(steps))
    frame = pd.DataFrame(rows, columns=["day", "ts_utc", "slot"])
    for column in COLUMNS:
        frame[column] = rng.normal(0.0, 1.0, len(frame))
    frame["target"] = np.arange(len(frame), dtype=np.float64)
    frame["fallback"] = FALLBACK
    return frame


def _run(frame: pd.DataFrame, first: date, end: date) -> WalkForwardResult:
    return walk_forward("tabpfn", SPEC, frame, first, end)


def _block(days: int = 4) -> tuple[pd.DataFrame, date]:
    """A frame with the history the variant asks for, and ``days`` days after it."""
    first = date(2025, 6, 11)
    return _frame(SPEC.first_train_day(first), tabpfn.CONTEXT_DAYS + days), first


def _start(frame: pd.DataFrame, day: date) -> int:
    return int(np.flatnonzero(frame["day"] == day)[0])


def test_the_variants_are_the_base_group_and_the_groups_of_ridge_full() -> None:
    assert tabpfn.SPECS["tabpfn"] == TabpfnSpec(("base",))
    assert SPECS["tabpfn_full"] == tabpfn.SPECS["tabpfn_full"]
    assert tabpfn.SPECS["tabpfn_full"].groups == ridge.SPECS["ridge_full"].groups
    assert {"tabpfn", "tabpfn_full"} <= set(SPECS)
    assert SPEC.first_train_day(date(2025, 6, 11)) == date(2024, 6, 11)
    assert (tabpfn.CONTEXT_DAYS, tabpfn.MAX_ROWS) == (365, 10_000)


def test_the_weights_are_the_pinned_version_2_file() -> None:
    assert tabpfn.MODEL == "Prior-Labs/TabPFN-v2-reg"
    assert tabpfn.REVISION == "02a44705ff7790b50cded404bc59adb94da456a1"
    assert tabpfn.WEIGHTS_FILE == "tabpfn-v2-regressor.ckpt"
    assert tabpfn.WEIGHTS_SHA256 == (
        "2ab5a07d5c41dfe6db9aa7ae106fc6de898326c2765be66505a07e2868c10736"
    )
    assert date(2025, 1, 5) == tabpfn.WEIGHTS_PUBLISHED
    assert "Prior Labs License 1.1" in tabpfn.LICENCE


@pytest.mark.parametrize("day", DAYS, ids=str)
def test_the_context_is_the_365_days_before_the_day_one_quarter_hour_per_hour(
    regressor: FakeRegressor, day: date
) -> None:
    frame = _frame(SPEC.first_train_day(day), tabpfn.CONTEXT_DAYS + 1)
    result = _run(frame, day, day + timedelta(days=1))
    (call,) = regressor.calls
    first = _start(frame, day)
    rows = call.price.astype(int)
    steps = len(call.known)
    assert (
        steps
        == len(result.forecasts)
        == {date(2025, 3, 30): 92, date(2025, 10, 26): 100}.get(day, 96)
    )
    # Nothing from the day itself or later, and the days are those of the 365 before it.
    assert rows.max() < first
    days = frame["day"].iloc[rows]
    assert days.min() >= day - timedelta(days=tabpfn.CONTEXT_DAYS)
    assert days.max() == day - timedelta(days=1)
    assert (np.diff(rows) > 0).all()
    ordinals = np.array([d.toordinal() for d in days])
    slots = frame["slot"].to_numpy()[rows]
    assert ((slots + ordinals) % 4 == 0).all()
    # One quarter-hour of each hour of the day: every group of 4 slots has one, up to the ends.
    last_day = rows[days.to_numpy() == day - timedelta(days=1)]
    assert len(last_day) == len(frame[frame["day"] == day - timedelta(days=1)]) // 4
    assert len(rows) == pytest.approx(365 * 24, abs=30)
    # The inputs of a context row are its columns and its slot, and the day's own inputs too.
    expected = np.column_stack([frame[COLUMNS].to_numpy(), frame["slot"].to_numpy()])
    np.testing.assert_allclose(call.context, expected[rows].astype(np.float32), rtol=1e-6)
    np.testing.assert_allclose(call.known, expected[first : first + steps], rtol=1e-6)
    assert call.output_type == "quantiles"
    assert call.quantiles == [0.1, 0.5, 0.9]


def test_the_inputs_are_the_columns_with_the_prices_and_the_slot_as_a_number(
    regressor: FakeRegressor,
) -> None:
    frame, first = _block()
    _run(frame, first, first + timedelta(days=1))
    (call,) = regressor.calls
    assert "price_d1" in COLUMNS
    assert call.known.shape == (96, len(COLUMNS) + 1)
    assert call.known[:, -1].tolist() == list(range(96))


def test_the_offset_rotates_by_one_quarter_hour_from_day_to_day() -> None:
    frame = _frame(date(2025, 6, 1), 6)
    days = np.array([d.toordinal() for d in frame["day"]])
    slots = frame["slot"].to_numpy()
    target = frame["target"].to_numpy()
    offsets = []
    for day in range(1, 5):
        rows = tabpfn.context_rows(days, slots, target, _start(frame, date(2025, 6, 1 + day)))
        newest = slots[rows[days[rows] == days[rows].max()]] % 4
        assert len(set(newest.tolist())) == 1
        offsets.append(int(newest[0]))
    # One day later the kept quarter-hour of each hour is the one before it, over all 4 offsets.
    assert offsets == [(offsets[0] - n) % 4 for n in range(4)]
    assert len(set(offsets)) == 4


def test_at_most_max_rows_are_kept_and_they_are_the_newest(
    regressor: FakeRegressor, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tabpfn, "MAX_ROWS", 100)
    frame, first = _block()
    _run(frame, first, first + timedelta(days=1))
    (call,) = regressor.calls
    assert len(call.price) == 100
    # The last row of the context is within the last 4 quarter-hours before the day.
    assert call.price[-1] >= _start(frame, first) - 4
    assert (np.diff(call.price) > 0).all()


def test_the_cap_does_not_bind_with_the_365_days_of_context(regressor: FakeRegressor) -> None:
    frame, first = _block()
    _run(frame, first, first + timedelta(days=1))
    assert len(regressor.calls[0].price) < tabpfn.MAX_ROWS


def test_a_row_without_a_price_is_left_out_and_a_missing_input_is_passed_as_nan(
    regressor: FakeRegressor,
) -> None:
    frame, first = _block()
    _run(frame, first, first + timedelta(days=1))
    kept = regressor.calls[0].price
    frame.loc[kept.astype(int)[[10, 500, 1000]], "target"] = np.nan
    frame.loc[kept.astype(int)[[20, 30]], "res_forecast"] = np.nan
    regressor.calls.clear()
    result = _run(frame, first, first + timedelta(days=1))
    (call,) = regressor.calls
    assert len(call.price) == len(kept) - 3
    assert not np.isnan(call.price).any()
    column = list(COLUMNS).index("res_forecast")
    assert np.isnan(call.context[:, column]).sum() == 2
    assert not np.isnan(call.known).any()
    assert result.fallback_days == []
    assert np.isfinite(result.forecasts["tabpfn"]).all()


def test_the_forecast_is_the_median_with_the_sorted_quantiles_as_its_own_band(
    regressor: FakeRegressor,
) -> None:
    frame, first = _block()
    forecasts = _run(frame, first, first + timedelta(days=1)).forecasts
    assert list(forecasts.columns) == ["day", "ts_utc", "tabpfn", "tabpfn_p10", "tabpfn_p90"]
    # The fake returns the quantiles in the order high, median, low.
    assert (forecasts["tabpfn"] - forecasts["tabpfn_p10"] == 1.0).all()
    assert (forecasts["tabpfn_p90"] - forecasts["tabpfn"] == 1.0).all()
    assert len(regressor.calls) == 1


def test_each_day_is_forecast_on_its_own_from_its_own_context_and_nothing_is_trained(
    regressor: FakeRegressor,
) -> None:
    frame, first = _block(days=10)
    result = _run(frame, first, first + timedelta(days=10))
    assert len(regressor.calls) == 10
    assert result.forecasts["day"].nunique() == 10
    # The context of the next day ends one day later, so the model sees the newest prices.
    newest = [call.price[-1] for call in regressor.calls]
    assert (np.diff(newest) > 90).all()
    # Two blocks of 7 days, each with its complete days as training days.
    assert [block for block, _ in result.training_days] == [first, first + timedelta(days=7)]
    assert (result.penalties, result.kept_inputs, result.trees, result.epochs) == ([], [], [], [])


def test_a_day_with_a_missing_input_falls_back_without_a_call_and_without_a_band(
    regressor: FakeRegressor,
) -> None:
    frame, first = _block()
    broken = first + timedelta(days=1)
    frame.loc[(frame["day"] == broken) & (frame["slot"] == 7), "net_load"] = np.nan
    result = _run(frame, first, first + timedelta(days=4))
    assert result.fallback_days == [broken]
    assert len(regressor.calls) == 3
    forecasts = result.forecasts
    day = forecasts[forecasts["day"] == broken]
    assert (day["tabpfn"] == FALLBACK).all()
    assert day[["tabpfn_p10", "tabpfn_p90"]].isna().all().all()
    rest = forecasts[forecasts["day"] != broken]
    assert (rest["tabpfn"] != FALLBACK).all()
    assert rest[["tabpfn_p10", "tabpfn_p90"]].notna().all().all()


def test_a_missing_price_input_is_a_fallback_unlike_for_chronos(regressor: FakeRegressor) -> None:
    frame, first = _block()
    frame.loc[frame["day"] == first, "price_d1"] = np.nan
    assert _run(frame, first, first + timedelta(days=2)).fallback_days == [first]
    assert len(regressor.calls) == 1


def test_fewer_than_90_complete_days_in_the_context_raise_the_error_of_ridge(
    regressor: FakeRegressor,
) -> None:
    first = date(2025, 8, 1)
    enough = _frame(first - timedelta(days=MIN_TRAIN_DAYS), MIN_TRAIN_DAYS + 1)
    _run(enough, first, first + timedelta(days=1))
    assert len(regressor.calls) == 1
    short = _frame(first - timedelta(days=MIN_TRAIN_DAYS - 1), MIN_TRAIN_DAYS)
    with pytest.raises(
        TooFewTrainingDaysError, match=r"tabpfn: 89 complete training days.*at least 90"
    ):
        _run(short, first, first + timedelta(days=1))
    assert len(regressor.calls) == 1
    # A day with a missing input is not complete, so it does not count.
    incomplete = _frame(first - timedelta(days=MIN_TRAIN_DAYS), MIN_TRAIN_DAYS + 1)
    incomplete.loc[incomplete["day"] == first - timedelta(days=5), "load_forecast"] = np.nan
    with pytest.raises(TooFewTrainingDaysError, match="89 complete training days"):
        _run(incomplete, first, first + timedelta(days=1))


def test_a_forecast_that_is_not_a_number_is_an_error() -> None:
    class Broken(FakeRegressor):
        @override
        def predict(
            self, x: npt.NDArray[np.float32], *, output_type: str, quantiles: list[float]
        ) -> list[tabpfn.Floats]:
            found = super().predict(x, output_type=output_type, quantiles=quantiles)
            found[1][3] = np.nan
            return found

    frame, first = _block()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(tabpfn, "load_regressor", Broken)
        with pytest.raises(TabpfnOutputError, match="not a finite number"):
            _run(frame, first, first + timedelta(days=1))


def test_the_record_has_the_weights_the_context_the_seed_and_the_device(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = tabpfn.settings()
    assert settings["model"] == "Prior-Labs/TabPFN-v2-reg"
    assert settings["revision"] == tabpfn.REVISION
    assert settings["sha256"] == tabpfn.WEIGHTS_SHA256
    assert settings["weights_published"] == "2025-01-05"
    assert settings["context_days"] == 365
    assert settings["max_rows"] == 10_000
    assert settings["seed"] == 0
    assert settings["device"] == "cpu"
    assert settings["package_version"]
    json.dumps(settings)
    monkeypatch.setenv("EPP_PRETRAINED_DEVICE", "cuda")
    assert tabpfn.settings()["device"] == "cuda"


def test_a_file_with_another_checksum_is_refused(tmp_path: Path) -> None:
    other = tmp_path / "tabpfn-v2-regressor.ckpt"
    other.write_bytes(b"not the weights")
    with pytest.raises(TabpfnWeightsError, match="not the pinned TabPFN-2 weights"):
        tabpfn.check_weights(other)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(tabpfn, "WEIGHTS_SHA256", hashlib.sha256(b"not the weights").hexdigest())
        tabpfn.check_weights(other)


class _Package:
    """A stand-in for the ``tabpfn`` package and ``huggingface_hub`` that records the loading."""

    def __init__(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, model_path: str = ""
    ) -> None:
        self.downloads: list[dict[str, object]] = []
        self.created: list[dict[str, object]] = []
        body = b"weights"
        monkeypatch.setattr(tabpfn, "WEIGHTS_SHA256", hashlib.sha256(body).hexdigest())
        self.body = body
        self.model_path = model_path
        outer = self

        class Regressor:
            model_path = ""

            @staticmethod
            def create_default_for_version(version: str, **kwargs: object) -> Regressor:
                outer.created.append({"version": version, **kwargs})
                found = Regressor()
                found.model_path = outer.model_path or str(kwargs["model_path"])
                return found

        def download(repo: str, filename: str, **kwargs: object) -> str:
            self.downloads.append({"repo": repo, "filename": filename, **kwargs})
            path = tabpfn.weights_file()
            path.parent.mkdir(parents=True)
            path.write_bytes(body)
            return str(path)

        monkeypatch.setitem(sys.modules, "tabpfn", types.SimpleNamespace(TabPFNRegressor=Regressor))
        monkeypatch.setitem(
            sys.modules,
            "tabpfn.constants",
            types.SimpleNamespace(ModelVersion=types.SimpleNamespace(V2="v2")),
        )
        monkeypatch.setitem(
            sys.modules, "huggingface_hub", types.SimpleNamespace(hf_hub_download=download)
        )
        monkeypatch.setattr(tabpfn, "require_tabpfn", lambda: None)
        monkeypatch.setenv("EPP_DATA_DIR", str(tmp_path))
        tabpfn.load_regressor.cache_clear()


def test_the_loader_downloads_once_pinned_without_a_token_and_then_stays_offline(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    package = _Package(monkeypatch, tmp_path)
    for name in (
        "HF_HUB_DISABLE_TELEMETRY",
        "TABPFN_DISABLE_TELEMETRY",
        "TABPFN_NO_BROWSER",
        "TABPFN_ALLOW_CPU_LARGE_DATASET",
    ):
        monkeypatch.setenv(name, "0")
    tabpfn.load_regressor()
    assert package.downloads == [
        {
            "repo": "Prior-Labs/TabPFN-v2-reg",
            "filename": "tabpfn-v2-regressor.ckpt",
            "revision": tabpfn.REVISION,
            "cache_dir": tmp_path / "huggingface",
            "token": False,
        }
    ]
    weights = tabpfn.weights_file()
    assert weights == (
        tmp_path
        / "huggingface"
        / "models--Prior-Labs--TabPFN-v2-reg"
        / "snapshots"
        / tabpfn.REVISION
        / "tabpfn-v2-regressor.ckpt"
    )
    assert package.created == [
        {"version": "v2", "model_path": str(weights), "device": "cpu", "random_state": 0}
    ]
    assert os.environ["HF_HUB_DISABLE_TELEMETRY"] == "1"
    assert os.environ["TABPFN_DISABLE_TELEMETRY"] == "1"
    assert os.environ["TABPFN_NO_BROWSER"] == "1"
    assert os.environ["TABPFN_ALLOW_CPU_LARGE_DATASET"] == "1"
    # With the weights in the cache the hub is not asked at all.
    tabpfn.load_regressor.cache_clear()
    tabpfn.load_regressor()
    assert len(package.downloads) == 1
    assert len(package.created) == 2
    tabpfn.load_regressor.cache_clear()


def test_weights_that_are_not_the_pinned_ones_are_refused_before_the_package_reads_them(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    package = _Package(monkeypatch, tmp_path)
    weights = tabpfn.weights_file()
    weights.parent.mkdir(parents=True)
    weights.write_bytes(b"another file")
    with pytest.raises(TabpfnWeightsError, match="not the pinned"):
        tabpfn.load_regressor()
    assert package.created == []
    tabpfn.load_regressor.cache_clear()


@pytest.mark.parametrize(
    "error",
    [OSError("no network"), httpx2.RemoteProtocolError("peer closed connection")],
    ids=["os", "http"],
)
def test_weights_that_cannot_be_loaded_are_an_epp_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, error: Exception
) -> None:
    _Package(monkeypatch, tmp_path)

    def download(*_args: object, **_kwargs: object) -> str:
        raise error

    monkeypatch.setitem(
        sys.modules, "huggingface_hub", types.SimpleNamespace(hf_hub_download=download)
    )
    tabpfn.load_regressor.cache_clear()
    expected = f"cannot load TabPFN-2: {type(error).__name__}: {error}"
    with pytest.raises(WeightsLoadError, match=expected):
        tabpfn.load_regressor()


def test_a_package_that_would_load_another_file_is_refused(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _Package(monkeypatch, tmp_path, model_path="/elsewhere/tabpfn-v2.5-regressor.ckpt")
    tabpfn.load_regressor.cache_clear()
    with pytest.raises(TabpfnWeightsError, match="would load /elsewhere"):
        tabpfn.load_regressor()
    tabpfn.load_regressor.cache_clear()


def test_cuda_without_a_gpu_is_an_error_that_names_the_gpu_build(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import torch  # noqa: PLC0415

    _Package(monkeypatch, tmp_path)
    monkeypatch.setenv("EPP_PRETRAINED_DEVICE", "cuda")
    monkeypatch.setattr(torch.cuda, "is_available", lambda: False)
    with pytest.raises(DeviceError, match=r"EPP_PRETRAINED_DEVICE=cuda.*make setup TORCH=gpu"):
        tabpfn.load_regressor()
    tabpfn.load_regressor.cache_clear()


def test_without_the_package_the_model_fails_with_a_clear_message(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(importlib.util, "find_spec", lambda _name: None)
    with pytest.raises(TabpfnMissingError, match=r"needs tabpfn.*make setup"):
        tabpfn.require_tabpfn()
    with pytest.raises(TabpfnMissingError):
        tabpfn.settings()
    tabpfn.load_regressor.cache_clear()
    with pytest.raises(TabpfnMissingError):
        tabpfn.load_regressor()


def test_the_cli_and_the_backtest_never_import_tabpfn_or_torch() -> None:
    code = (
        "import sys\n"
        "import epp.cli, epp.backtest.run, epp.models\n"
        "from epp.models import SPECS\n"
        "assert 'tabpfn' in SPECS and 'tabpfn_full' in SPECS\n"
        "for name in ('torch', 'tabpfn', 'huggingface_hub', 'skrub'):\n"
        "    assert name not in sys.modules, name + ' was imported'\n"
    )
    done = subprocess.run(  # noqa: S603
        [sys.executable, "-I", "-c", code], capture_output=True, text=True, check=False
    )
    assert done.returncode == 0, done.stderr


# The real weights, if they were downloaded to the folder of the data (the first backtest with
# tabpfn does it): ``EPP_DATA_DIR`` as it is set when the tests are collected.
_DATA = Path(os.environ.get("EPP_DATA_DIR", "data")).resolve()
_WEIGHTS = (
    _DATA
    / "huggingface"
    / "models--Prior-Labs--TabPFN-v2-reg"
    / "snapshots"
    / tabpfn.REVISION
    / "tabpfn-v2-regressor.ckpt"
)


@pytest.mark.skipif(
    not _WEIGHTS.exists(),
    reason=f"the TabPFN-2 weights are not in {_WEIGHTS.parent}: "
    "run `make backtest MODELS=tabpfn` once, or set EPP_DATA_DIR to a folder that has them",
)
# Importing tabpfn warns once from its own ``__init__``, and warnings are errors here.
@pytest.mark.filterwarnings(r"ignore:Importing from 'tabpfn.model.loading':DeprecationWarning")
def test_the_real_weights_forecast_a_daily_pattern_offline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("EPP_DATA_DIR", str(_DATA))
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    tabpfn.load_regressor.cache_clear()
    quarter = np.arange(400 * 4 + 96)
    slot = (quarter % 96).astype(np.float64)
    pattern = 100.0 + 30.0 * np.sin(2 * np.pi * slot / 96)
    inputs = np.column_stack([pattern * 2.0, slot])
    price = pattern[: 400 * 4].copy()
    context = inputs[: 400 * 4].copy()
    context[[10, 300], 0] = np.nan  # a missing input is handled by the model
    try:
        found = tabpfn.forecast_day(tabpfn.load_regressor(), context, price, inputs[400 * 4 :])
    finally:
        tabpfn.load_regressor.cache_clear()
    assert found.shape == (96, 3)
    assert np.isfinite(found).all()
    assert (np.diff(found, axis=1) >= 0).all()
    assert np.abs(found[:, 1] - pattern[400 * 4 :]).mean() < 10.0
