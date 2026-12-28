"""Chronos-2: a pretrained forecasting model, used as it is (no fine-tuning).

It is not trained here. For each delivery day D the model gets the price of the ``CONTEXT``
quarter-hours (84 days) that end at the last quarter-hour before D, and the covariates of the
variant (the ``base`` columns without the price columns: it sees the prices itself): their past
values over the same quarter-hours, and their values for D as known covariates. It returns the
10%, 50% and 90% quantiles of every quarter-hour of D, sorted so they never cross. The point
forecast is the median, and the band is the model's own, as for the DDNN.

A missing price or covariate in the context is passed as NaN. The model builds its attention mask
from the NaN values, so it ignores a missing value and nothing is filled in. A day whose own
covariates are missing is not forecast: it falls back, as for every model (``walk_forward``).

The weights are ``MODEL`` at the commit ``REVISION``, a commit that has them and the Apache-2.0
licence of the model card. They are downloaded to ``EPP_DATA_DIR/huggingface`` the first time they
are needed, without a token and with the hub's telemetry off, and read from there afterwards
without any network. The weights were published on ``WEIGHTS_PUBLISHED`` and may have seen the
prices of the days before, so only days after that are certain to be unseen by it.

This module imports neither torch nor chronos until ``load_pipeline`` runs, so the CLI, an
ingest and a backtest without ``chronos`` never load them.
"""

import functools
import importlib.metadata
import importlib.util
import logging
import os
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Final, Protocol, TypedDict

import numpy as np
import numpy.typing as npt

from epp.config import get_settings
from epp.errors import EppError, WeightsLoadError
from epp.models.ddnn import DeviceError, device_memory_errors

logger = logging.getLogger(__name__)

MODEL: Final = "amazon/chronos-2"
# The commit that added the weights (2025-10-30). The name and the weights of later commits are
# the same: this one is pinned so a change of the repository can never change a result.
REVISION: Final = "95a9710e2596287d08352589f42634fa5abdf0a7"
LICENCE: Final = "Apache-2.0"
# The files of the pinned commit that are downloaded and loaded.
FILES: Final = ["config.json", "model.safetensors"]
WEIGHTS_PUBLISHED: Final = date(2025, 10, 30)
PACKAGE: Final = "chronos-forecasting"
# Quarter-hours of context: 84 days, a multiple of the 96 quarter-hours of a day, and less than
# the 8192 the model accepts.
CONTEXT_DAYS: Final = 84
CONTEXT: Final = CONTEXT_DAYS * 96
# The quantiles of the forecast: the band and the point forecast.
QUANTILES: Final = [0.1, 0.5, 0.9]
DTYPE: Final = "float32"
# A day has 92 to 100 quarter-hours, so the history that holds a context must start a day earlier
# than the 84 days if a clock change falls in between.
HISTORY_DAYS: Final = CONTEXT_DAYS + 1

Floats = npt.NDArray[np.float64]
Ints = npt.NDArray[np.int_]


class ChronosMissingError(EppError):
    """chronos-forecasting is not installed, so Chronos-2 cannot run."""


class ChronosOutputError(EppError):
    """Chronos-2 returned a forecast that is not a finite number."""


class Item(TypedDict):
    """One series to forecast: its context and its covariates."""

    target: npt.NDArray[np.float32]
    past_covariates: dict[str, npt.NDArray[np.float32]]
    future_covariates: dict[str, npt.NDArray[np.float32]]


class Pipeline(Protocol):
    """What this module needs of a ``chronos.Chronos2Pipeline`` (a test passes a small fake)."""

    def predict_quantiles(
        self,
        inputs: list[Item],
        prediction_length: int,
        quantile_levels: list[float],
        context_length: int,
    ) -> tuple[Sequence[npt.ArrayLike], object]:
        """Return the quantiles of each input, shaped (variates, steps, quantiles)."""
        ...


@dataclass(frozen=True)
class ChronosSpec:
    """The feature groups whose columns (without the prices) Chronos-2 gets as covariates."""

    groups: tuple[str, ...]

    def first_train_day(self, block_start: date) -> date:
        """Return the first day of the history the block that starts on ``block_start`` needs."""
        return block_start - timedelta(days=HISTORY_DAYS)


SPECS: Final = {
    "chronos": ChronosSpec(("base",)),
}


def cache_dir() -> Path:
    """Return the folder of the downloaded weights, inside ``EPP_DATA_DIR``."""
    return get_settings().data_dir / "huggingface"


def weights_file() -> Path:
    """Return the file of the pinned weights in the cache (it may not exist yet)."""
    folder = "models--" + MODEL.replace("/", "--")
    return cache_dir() / folder / "snapshots" / REVISION / "model.safetensors"


def require_chronos() -> None:
    """Raise ``ChronosMissingError`` with the way to install it if it cannot be imported."""
    if importlib.util.find_spec("chronos") is None:
        msg = (
            "the chronos model needs chronos-forecasting and torch, which are not installed: "
            "run `make setup` (add TORCH=gpu for an NVIDIA GPU)"
        )
        raise ChronosMissingError(msg)


def settings() -> dict[str, object]:
    """Return the weights, the package, the context and the device of Chronos-2, for the record.

    Raises ``ChronosMissingError`` if the package is not installed.
    """
    require_chronos()
    return {
        "model": MODEL,
        "revision": REVISION,
        "licence": LICENCE,
        "weights_published": WEIGHTS_PUBLISHED.isoformat(),
        "package": PACKAGE,
        "package_version": importlib.metadata.version(PACKAGE),
        "context_length": CONTEXT,
        "quantiles": QUANTILES,
        "dtype": DTYPE,
        "device": get_settings().pretrained_device,
    }


@functools.cache
def load_pipeline() -> Pipeline:
    """Return the Chronos-2 pipeline on ``EPP_PRETRAINED_DEVICE``, loaded once per process.

    The weights are downloaded to ``cache_dir()`` if they are not there yet. If they are, nothing
    is requested from the network. Raises ``ChronosMissingError`` without the package,
    ``DeviceError`` for ``cuda`` if torch sees no GPU, for example with the CPU build, and
    ``WeightsLoadError`` if the weights cannot be downloaded or loaded.
    """
    require_chronos()
    # Before the hub is imported, which reads it once.
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    import httpx2  # noqa: PLC0415 (the HTTP client of the hub, installed with the torch groups)
    import torch  # noqa: PLC0415
    from chronos import Chronos2Pipeline  # noqa: PLC0415
    from safetensors import SafetensorError  # noqa: PLC0415

    device = get_settings().pretrained_device
    if device == "cuda" and not torch.cuda.is_available():
        msg = (
            "EPP_PRETRAINED_DEVICE=cuda but torch sees no GPU: use the GPU build "
            "(make setup TORCH=gpu)"
        )
        raise DeviceError(msg)
    snapshot = weights_file().parent
    local = all((snapshot / name).exists() for name in FILES)
    logger.info(
        "loading Chronos-2 %s on %s (%s)",
        REVISION[:12],
        device,
        "from the cache" if local else "downloading the weights",
        extra={"device": device},
    )
    try:
        if not local:
            from huggingface_hub import snapshot_download  # noqa: PLC0415

            snapshot_download(
                MODEL, revision=REVISION, allow_patterns=FILES, cache_dir=cache_dir(), token=False
            )
        # A folder, never the name of the repository: chronos looks for a `peft` adapter of a name
        # in the main branch, not in the pinned commit, and would load what is added there.
        pipeline: Pipeline = Chronos2Pipeline.from_pretrained(
            snapshot, local_files_only=True, device_map=device, dtype=torch.float32
        )
    except (OSError, RuntimeError, SafetensorError, httpx2.HTTPError) as exc:
        msg = f"cannot load Chronos-2: {type(exc).__name__}: {exc}"
        raise WeightsLoadError(msg) from exc
    return pipeline


def forecast_day(
    pipeline: Pipeline, past: Floats, target: Floats, known: Floats, names: list[str]
) -> Floats:
    """Return P10, P50 and P90 (columns) of the quarter-hours of one delivery day.

    ``target`` is the price of the ``CONTEXT`` quarter-hours before the day, ``past`` the
    covariates over the same quarter-hours (rows, ``names``) and ``known`` the covariates of the
    day itself, one row per quarter-hour. NaN means missing. Raises ``ChronosOutputError`` if a
    forecast is not a finite number.
    """
    steps = len(known)
    item: Item = {
        "target": target.astype(np.float32),
        "past_covariates": {name: past[:, k].astype(np.float32) for k, name in enumerate(names)},
        "future_covariates": {name: known[:, k].astype(np.float32) for k, name in enumerate(names)},
    }
    with device_memory_errors("Chronos-2"):
        quantiles, _ = pipeline.predict_quantiles(
            [item], prediction_length=steps, quantile_levels=QUANTILES, context_length=CONTEXT
        )
    found = np.sort(np.asarray(quantiles[0], dtype=np.float64).reshape(steps, len(QUANTILES)), 1)
    if not np.isfinite(found).all():
        msg = "a Chronos-2 forecast is not a finite number"
        raise ChronosOutputError(msg)
    return found
