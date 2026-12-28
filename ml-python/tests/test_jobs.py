import os
import subprocess
import sys
from datetime import date
from types import SimpleNamespace

import pandas as pd
import pytest

from epp.jobs import forecast, score
from epp.models.ddnn import device_memory_errors
from epp.slots import intervals
from epp.store.forecasts import ForecastRun, LiveForecastError


def test_only_the_models_that_need_no_fit_are_supported() -> None:
    assert forecast.MODELS == ("chronos", "tabpfn", "tabpfn_full", "average", "average_full")
    with pytest.raises(forecast.UnsupportedModelError, match="cannot forecast with 'ridge'"):
        # No connection: the name is refused before it is used.
        forecast.run_forecast(None, date(2025, 10, 25), "ridge")  # ty: ignore[invalid-argument-type]


def test_the_out_of_memory_errors_of_torch_and_tabpfn_become_an_epp_error() -> None:
    # In a process of its own: an import of the real tabpfn stays in ``sys.modules``.
    code = (
        "import torch\n"
        "from tabpfn.errors import TabPFNCUDAOutOfMemoryError\n"
        "from epp.models.ddnn import DeviceMemoryError, device_memory_errors\n"
        "for error in (torch.OutOfMemoryError(), TabPFNCUDAOutOfMemoryError()):\n"
        "    try:\n"
        "        with device_memory_errors('a model'):\n"
        "            raise error\n"
        "    except DeviceMemoryError:\n"
        "        continue\n"
        "    raise SystemExit(1)\n"
    )
    env = {**os.environ, "TABPFN_DISABLE_TELEMETRY": "1"}
    subprocess.run([sys.executable, "-c", code], check=True, env=env)  # noqa: S603 (our own code)


def test_other_errors_of_a_model_pass_unchanged() -> None:
    def broken() -> None:
        with device_memory_errors("a model"):
            msg = "a bug"
            raise RuntimeError(msg)

    with pytest.raises(RuntimeError, match="a bug"):
        broken()


_DAY = date(2025, 11, 12)


def _computed(*models: str, fallen: tuple[str, ...] = (), missing: tuple[str, ...] = ()):  # noqa: ANN202
    """Return a stand-in for ``compute_forecasts``: P50 above its own band, NaN if ``missing``."""

    def compute(*args: object, **_: object) -> SimpleNamespace:
        asked = models if len(args) > 3 else ()
        columns: dict[str, object] = {"ts_utc": intervals(_DAY)}
        for name in (*asked, "yesterday", "last_week", "epf_naive"):
            value = float("nan") if name in missing else 10.0
            columns |= {name: value, f"{name}_p10": value - 2, f"{name}_p90": value - 1}
        runs = {
            name: SimpleNamespace(fallback_days=[_DAY] if name in fallen else []) for name in asked
        }
        return SimpleNamespace(table=pd.DataFrame(columns), runs=runs)

    return compute


def _values(
    monkeypatch: pytest.MonkeyPatch, compute: object, **kwargs: bool
) -> dict[str, forecast.ModelForecast]:
    monkeypatch.setattr(forecast, "compute_forecasts", compute)
    found = forecast.forecast_values(None, _DAY, "average", **kwargs)  # ty: ignore[invalid-argument-type]
    assert found[0].model == "average"
    return {f.model: f for f in found}


def test_each_model_has_its_own_fallback_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    compute = _computed("chronos", "tabpfn", "average", fallen=("tabpfn",))
    found = _values(monkeypatch, compute)
    assert {name: (f.fallback, f.ran) for name, f in found.items()} == {
        "average": (False, True),
        "chronos": (False, True),
        "tabpfn": (True, True),
        "yesterday": (False, False),
        "last_week": (False, False),
        "epf_naive": (False, False),
    }
    # Only the band of a model's own forecast is left as it is.
    assert found["chronos"].values["p90"].iloc[0] == 9.0
    assert found["tabpfn"].values["p90"].iloc[0] == 10.0
    assert found["epf_naive"].values["p90"].iloc[0] == 10.0


def test_without_the_model_the_naive_forecast_is_stored_for_it_and_for_itself(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    found = _values(monkeypatch, _computed(), naive=True)
    assert {name: f.fallback for name, f in found.items()} == {
        "average": True,
        "yesterday": False,
        "last_week": False,
        "epf_naive": False,
    }


def test_a_baseline_without_values_does_not_stop_the_model(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    missing = ("yesterday", "last_week", "epf_naive")
    found = _values(monkeypatch, _computed("average", missing=missing))
    assert list(found) == ["average"]
    assert "no epf_naive forecast" in caplog.text
    with pytest.raises(forecast.NoForecastError):
        _values(monkeypatch, _computed("average", missing=("average",)))


@pytest.mark.parametrize("kept", ["chronos", "average"])
def test_only_the_kept_run_of_the_asked_model_is_an_error(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, kept: str
) -> None:
    def replace(_: object, runs: list[tuple[ForecastRun, pd.DataFrame]]) -> dict[str, object]:
        return {
            run.model: LiveForecastError(f"{run.model} is kept") if run.model == kept else 7
            for run, _ in runs
        }

    monkeypatch.setattr(forecast, "replace_forecasts", replace)
    monkeypatch.setattr(forecast, "model_config", lambda _: {})
    monkeypatch.setattr(forecast, "git_state", lambda: SimpleNamespace(sha="a", dirty=False))
    monkeypatch.setattr(forecast, "lock_sha256", lambda: "b")
    monkeypatch.setattr(forecast, "Snapshot", lambda *_: None)
    monkeypatch.setattr(forecast, "compute_forecasts", _computed("chronos", "tabpfn", "average"))
    if kept == "average":
        with pytest.raises(LiveForecastError, match="average is kept"):
            forecast.run_forecast(None, _DAY, "average")  # ty: ignore[invalid-argument-type]
    else:
        assert forecast.run_forecast(None, _DAY, "average") == 7  # ty: ignore[invalid-argument-type]
        assert "chronos is kept" in caplog.text


def test_the_stored_naive_forecast_is_scored_on_its_own_values() -> None:
    stamps = intervals(_DAY)
    run = pd.DataFrame(
        {"model": "epf_naive", "ts_utc": stamps, "p10": 0.0, "p50": 104.0, "p90": 200.0}
    )
    # Recomputed at score time it would be 90: the stored 104 is what was forecast.
    found = score._score(run, _DAY, pd.Series(90.0, stamps), pd.Series(100.0, stamps))
    assert (found.mae, found.naive_mae, found.rmae) == (4.0, 4.0, 1.0)
