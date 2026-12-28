"""TabPFN-2: a pretrained tabular regressor, used as it is (no tuning, no fine-tuning).

It is not trained here. TabPFN reads a table of rows in one forward pass and predicts new rows
from them, so for each delivery day D the "fit" is only handing it the context: the rows of the
``CONTEXT_DAYS`` (365) days before D, one quarter-hour per hour with the offset rotating from day
to day (``context_rows``), at most ``MAX_ROWS`` of them, the newest ones. A row is the columns of
the variant (the price columns too) and the slot of the quarter-hour as a number. The model
returns the 10%, 50% and 90% quantiles of every quarter-hour of D, sorted so they never cross. The
point forecast is the median and the band is the model's own, as for the DDNN and Chronos-2.

Because the context is read again for each day, the model sees the newest prices every day, while
the trained models (Ridge, LEAR, trees, DDNN) are only refitted every 7 days.

A row whose price is missing is left out of the context. A missing input in the context is passed
as NaN, which TabPFN handles itself, and nothing is filled in. A day whose own inputs are missing
is not forecast: it falls back, as for every model (``walk_forward``).

Only the weights of TabPFN version 2 are used: ``MODEL`` at the commit ``REVISION``, the file
``WEIGHTS_FILE`` with the checksum ``WEIGHTS_SHA256``. The later versions are non-commercial and
ask for a licence acceptance in a browser, so the loader never lets the package choose a file: it
downloads the pinned one (without a token) to ``EPP_DATA_DIR/huggingface`` the first time, reads it
from there afterwards without any network, checks its checksum and hands the path to the package.
The weights were published on ``WEIGHTS_PUBLISHED`` and the model card does not state the data
they were trained on, so only days after that are certain to be unseen by them.

This module imports neither torch nor tabpfn until ``load_regressor`` runs, so the CLI, an ingest
and a backtest without ``tabpfn`` never load them.
"""

import functools
import hashlib
import importlib.metadata
import importlib.util
import logging
import os
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Final, Literal, Protocol

import numpy as np
import numpy.typing as npt

from epp.config import get_settings
from epp.errors import EppError, WeightsLoadError
from epp.models.ddnn import DeviceError, device_memory_errors
from epp.models.ridge import SLOTS_PER_HOUR, window_start

logger = logging.getLogger(__name__)

MODEL: Final = "Prior-Labs/TabPFN-v2-reg"
# The head of the repository when it was pinned: it has the weights and the Prior Labs License 1.1.
# The file is unchanged since 2025-01-05 and a commit hash can never change a result.
REVISION: Final = "02a44705ff7790b50cded404bc59adb94da456a1"
WEIGHTS_FILE: Final = "tabpfn-v2-regressor.ckpt"
WEIGHTS_SHA256: Final = "2ab5a07d5c41dfe6db9aa7ae106fc6de898326c2765be66505a07e2868c10736"
WEIGHTS_BYTES: Final = 44_390_977
WEIGHTS_PUBLISHED: Final = date(2025, 1, 5)
LICENCE: Final = "Prior Labs License 1.1 (Apache-2.0 with an attribution clause)"
PACKAGE: Final = "tabpfn"
# The days before the delivery day that the context is taken from.
CONTEXT_DAYS: Final = 365
# The most rows of a context: the size TabPFN-2 was built for.
MAX_ROWS: Final = 10_000
QUANTILES: Final = [0.1, 0.5, 0.9]
SEED: Final = 0

Floats = npt.NDArray[np.float64]
Ints = npt.NDArray[np.int_]


class TabpfnMissingError(EppError):
    """tabpfn is not installed, so TabPFN-2 cannot run."""


class TabpfnWeightsError(EppError):
    """The weights that the package would load are not the pinned TabPFN-2 weights."""


class TabpfnOutputError(EppError):
    """TabPFN-2 returned a forecast that is not a finite number."""


class Regressor(Protocol):
    """What this module needs of a ``tabpfn.TabPFNRegressor`` (a test passes a small fake)."""

    def fit(self, x: npt.NDArray[np.float32], y: npt.NDArray[np.float32], /) -> object:
        """Take the context."""
        ...

    def predict(
        self,
        x: npt.NDArray[np.float32],
        /,
        *,
        output_type: Literal["quantiles"],
        quantiles: list[float],
    ) -> npt.ArrayLike:
        """Return one array per quantile, each with a value per row of ``x``."""
        ...


@dataclass(frozen=True)
class TabpfnSpec:
    """The feature groups whose columns (the prices too) TabPFN-2 gets, besides the slot."""

    groups: tuple[str, ...]

    def first_train_day(self, block_start: date) -> date:
        """Return the first day of the context of the block that starts on ``block_start``."""
        return window_start(block_start, CONTEXT_DAYS)


SPECS: Final = {
    "tabpfn": TabpfnSpec(("base",)),
    "tabpfn_full": TabpfnSpec(("base", "weather", "henex", "requirements", "availability")),
}


def cache_dir() -> Path:
    """Return the folder of the downloaded weights, inside ``EPP_DATA_DIR``."""
    return get_settings().data_dir / "huggingface"


def weights_file() -> Path:
    """Return the file of the pinned weights in the cache (it may not exist yet)."""
    folder = "models--" + MODEL.replace("/", "--")
    return cache_dir() / folder / "snapshots" / REVISION / WEIGHTS_FILE


def require_tabpfn() -> None:
    """Raise ``TabpfnMissingError`` with the way to install it if it cannot be imported."""
    if importlib.util.find_spec("tabpfn") is None:
        msg = (
            "the tabpfn model needs tabpfn and torch, which are not installed: "
            "run `make setup` (add TORCH=gpu for an NVIDIA GPU)"
        )
        raise TabpfnMissingError(msg)


def settings() -> dict[str, object]:
    """Return the weights, the package, the context and the device of TabPFN-2, for the record.

    Raises ``TabpfnMissingError`` if the package is not installed.
    """
    require_tabpfn()
    return {
        "model": MODEL,
        "revision": REVISION,
        "file": WEIGHTS_FILE,
        "sha256": WEIGHTS_SHA256,
        "licence": LICENCE,
        "weights_published": WEIGHTS_PUBLISHED.isoformat(),
        "package": PACKAGE,
        "package_version": importlib.metadata.version(PACKAGE),
        "context_days": CONTEXT_DAYS,
        "max_rows": MAX_ROWS,
        "quantiles": QUANTILES,
        "seed": SEED,
        "device": get_settings().pretrained_device,
    }


def check_weights(path: Path) -> None:
    """Raise ``TabpfnWeightsError`` unless ``path`` is the file with the pinned checksum."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    if digest.hexdigest() != WEIGHTS_SHA256:
        msg = f"{path} is not the pinned TabPFN-2 weights (sha256 {WEIGHTS_SHA256})"
        raise TabpfnWeightsError(msg)


@functools.cache
def load_regressor() -> Regressor:
    """Return the TabPFN-2 regressor on ``EPP_PRETRAINED_DEVICE``, loaded once per process.

    The pinned weights are downloaded to ``cache_dir()`` if they are not there yet. If they are,
    nothing is requested from the network. Raises ``TabpfnMissingError`` without the package,
    ``DeviceError`` for ``cuda`` if torch sees no GPU, ``WeightsLoadError`` if the file cannot be
    downloaded, read or loaded, and ``TabpfnWeightsError`` if the file or the file that the package
    loaded is not the pinned one. The regressor is fitted again for each day, with the same seed.
    """
    require_tabpfn()
    # Before the packages are imported, which read them once: no telemetry, no browser login, and
    # a context of thousands of rows on the CPU, which the package refuses above 1000 by default.
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    os.environ["TABPFN_DISABLE_TELEMETRY"] = "1"
    os.environ["TABPFN_NO_BROWSER"] = "1"
    os.environ["TABPFN_ALLOW_CPU_LARGE_DATASET"] = "1"
    import httpx2  # noqa: PLC0415 (the HTTP client of the hub, installed with the torch groups)
    import torch  # noqa: PLC0415

    device = get_settings().pretrained_device
    if device == "cuda" and not torch.cuda.is_available():
        msg = (
            "EPP_PRETRAINED_DEVICE=cuda but torch sees no GPU: use the GPU build "
            "(make setup TORCH=gpu)"
        )
        raise DeviceError(msg)
    path = weights_file()
    local = path.exists()
    logger.info(
        "loading TabPFN-2 %s on %s (%s)",
        REVISION[:12],
        device,
        "from the cache" if local else "downloading the weights",
        extra={"device": device},
    )
    from tabpfn import TabPFNRegressor  # noqa: PLC0415
    from tabpfn.constants import ModelVersion  # noqa: PLC0415

    try:
        if not local:
            from huggingface_hub import hf_hub_download  # noqa: PLC0415

            downloaded = hf_hub_download(
                MODEL, WEIGHTS_FILE, revision=REVISION, cache_dir=cache_dir(), token=False
            )
            path = Path(downloaded)
        check_weights(path)
        regressor: Regressor = TabPFNRegressor.create_default_for_version(
            ModelVersion.V2, model_path=str(path), device=device, random_state=SEED
        )
    except (OSError, RuntimeError, httpx2.HTTPError) as exc:
        msg = f"cannot load TabPFN-2: {type(exc).__name__}: {exc}"
        raise WeightsLoadError(msg) from exc
    if Path(str(getattr(regressor, "model_path", ""))) != path:
        msg = f"the package would load {getattr(regressor, 'model_path', None)}, not {path}"
        raise TabpfnWeightsError(msg)
    return regressor


def context_rows(days: Ints, slots: Ints, target: Floats, first: int) -> Ints:
    """Return the rows of the context of the day that starts at row ``first``, oldest first.

    ``days`` (day ordinals, sorted), ``slots`` and ``target`` are those of the whole frame. The
    context is the rows of the ``CONTEXT_DAYS`` days before the day, never a row of the day or
    later. Of each hour one quarter-hour is kept, the offset rotating by one quarter-hour from
    day to day (the rows with ``(slot + day) % 4 == 0``), and a row without a price is left out.
    At most ``MAX_ROWS`` are kept, the newest.
    """
    low = int(np.searchsorted(days, days[first] - CONTEXT_DAYS))
    rows = np.arange(low, first)
    keep = ((slots[rows] + days[rows]) % SLOTS_PER_HOUR == 0) & ~np.isnan(target[rows])
    newest: Ints = rows[keep][-MAX_ROWS:]
    return newest


def forecast_day(regressor: Regressor, context: Floats, price: Floats, known: Floats) -> Floats:
    """Return P10, P50 and P90 (columns) of the quarter-hours of one delivery day.

    ``context`` holds the inputs of the context rows, ``price`` their prices and ``known`` the
    inputs of the day, one row per quarter-hour. NaN in an input means missing. Raises
    ``TabpfnOutputError`` if a forecast is not a finite number.
    """
    with device_memory_errors("TabPFN-2"):
        regressor.fit(context.astype(np.float32), price.astype(np.float32))
        quantiles = regressor.predict(
            known.astype(np.float32), output_type="quantiles", quantiles=QUANTILES
        )
    found = np.sort(np.asarray(quantiles, dtype=np.float64).T.reshape(len(known), -1), axis=1)
    if not np.isfinite(found).all():
        msg = "a TabPFN-2 forecast is not a finite number"
        raise TabpfnOutputError(msg)
    return found
