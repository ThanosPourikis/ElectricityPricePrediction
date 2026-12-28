"""DDNN: a feed-forward network that forecasts the whole price distribution of the day.

One network for all 96 quarter-hour slots. It has one training row per delivery day, the 247
inputs of LEAR (``epp.features_lear``), and its output is the four parameters of a Johnson SU
distribution for each slot, in the transformed price. The inputs and the target are scaled as
LEAR does (``epp.models.scaling``), on the training days only. The loss is the negative log
likelihood. An ensemble of ``MEMBERS`` networks is trained, each with its own seed for the weights
and for the 20% of the training days that stop it early (best weights restored). The forecast
averages the members' quantiles at 10%, 50% and 90% (closed form) and transforms them back to
EUR/MWh, which is monotone, so the three never cross. The point forecast is the median, because
the score is the MAE. The settings are fixed (named constants below), set once and not tuned on
any result.

This module has no torch import: torch is only imported by ``epp.models.ddnn_net`` when a DDNN is
fitted, so the CLI, an ingest and a backtest without a DDNN never load it.
"""

import importlib.util
import sys
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from statistics import NormalDist
from typing import Any, Final

import numpy as np
import numpy.typing as npt

from epp.errors import EppError
from epp.features_lear import COLUMNS, DOW_COLUMNS
from epp.models.ridge import window_start
from epp.models.scaling import RobustAsinh, transform_inputs
from epp.slots import SLOTS_PER_DAY

# Fewer complete training days than this is an error, as for LEAR.
MIN_TRAIN_DAYS: Final = 300
HIDDEN: Final = 256
LAYERS: Final = 2
DROPOUT: Final = 0.1
LEARNING_RATE: Final = 1e-3
BATCH: Final = 32
# The largest norm of the gradient of a step: a larger gradient is scaled down to it.
GRAD_CLIP: Final = 1.0
# Upper limit of the number of epochs, and how many more epochs without a better loss on the
# validation days end the training.
MAX_EPOCHS: Final = 1500
PATIENCE: Final = 50
# The share of the training days kept out of the fit to stop it early.
VALIDATION_SHARE: Final = 0.2
MEMBERS: Final = 4
SEED: Final = 0
THREADS: Final = 4
# The scale and the tail parameter of the distribution are softplus of the output plus this floor,
# so they stay positive and the loss cannot blow up.
PARAMETER_FLOOR: Final = 1e-2
PARAMETERS: Final = 4
# The quantiles of the forecast: the band and the point forecast.
LOW, MEDIAN, HIGH = 0.1, 0.5, 0.9

Floats = npt.NDArray[np.float64]
Ints = npt.NDArray[np.int_]
# Maps the transformed inputs (rows, inputs) to the distribution parameters (rows, slots, 4):
# location, scale, skewness and tail weight of the Johnson SU, in the transformed price.
Network = Callable[[Floats], Floats]


class TorchMissingError(EppError):
    """torch is not installed, so a DDNN cannot be fitted."""


class DeviceError(EppError):
    """``EPP_DDNN_DEVICE`` or ``EPP_PRETRAINED_DEVICE`` asks for a GPU that torch cannot use."""


class DeviceMemoryError(EppError):
    """The device ran out of memory while a model was forecasting."""


@contextmanager
def device_memory_errors(model: str) -> Generator[None]:
    """Turn the out-of-memory error of torch, or of TabPFN, into a ``DeviceMemoryError``.

    Every other error passes unchanged. Neither package is imported here: an error of a package
    that was never imported cannot happen.
    """
    try:
        yield
    except Exception as exc:
        found = (
            getattr(sys.modules.get("torch"), "OutOfMemoryError", None),
            getattr(sys.modules.get("tabpfn.errors"), "TabPFNOutOfMemoryError", None),
        )
        if not isinstance(exc, tuple(kind for kind in found if isinstance(kind, type))):
            raise
        msg = f"{model} ran out of device memory: {type(exc).__name__}"
        raise DeviceMemoryError(msg) from exc


class TrainingDivergedError(EppError):
    """The loss of a network is not a number or is infinite, so there is no forecast."""


@dataclass(frozen=True)
class DdnnSpec:
    """How many days a DDNN variant trains on."""

    train_days: int

    def first_train_day(self, block_start: date) -> date:
        """Return the first training day of the block that starts on ``block_start``."""
        return window_start(block_start, self.train_days)


SPECS: Final = {
    "ddnn": DdnnSpec(730),
    "ddnn_long": DdnnSpec(1460),
}


def require_torch() -> None:
    """Raise ``TorchMissingError`` with the way to install it if torch cannot be imported."""
    if importlib.util.find_spec("torch") is None:
        msg = (
            "the ddnn models need torch, which is not installed: run `make setup` "
            "(add TORCH=gpu for an NVIDIA GPU)"
        )
        raise TorchMissingError(msg)


def settings() -> dict[str, Any]:
    """Return every fixed setting and the device of a DDNN, for the record of a run."""
    require_torch()
    from epp.models import ddnn_net  # noqa: PLC0415

    return {
        "inputs": len(COLUMNS),
        "hidden": [HIDDEN] * LAYERS,
        "dropout": DROPOUT,
        "learning_rate": LEARNING_RATE,
        "batch": BATCH,
        "grad_clip": GRAD_CLIP,
        "max_epochs": MAX_EPOCHS,
        "patience": PATIENCE,
        "validation_share": VALIDATION_SHARE,
        "members": MEMBERS,
        "seeds": [SEED + member for member in range(MEMBERS)],
        "threads": THREADS,
        "parameter_floor": PARAMETER_FLOOR,
        "device": ddnn_net.select_device(),
    }


def johnson_su_quantile(params: Floats, level: float) -> Floats:
    """Return the quantile at ``level`` of the Johnson SU distributions of ``params``.

    ``params`` ends in the four parameters (location, scale, skewness, tail weight). With
    z = (x - location) / scale: asinh(z) * tail weight + skewness is a standard normal, so
    x = location + scale * sinh((normal quantile - skewness) / tail weight).
    """
    location, scale, skewness, tail = (params[..., n] for n in range(PARAMETERS))
    with np.errstate(over="ignore"):
        return np.asarray(
            location + scale * np.sinh((NormalDist().inv_cdf(level) - skewness) / tail),
            dtype=np.float64,
        )


@dataclass(frozen=True)
class Quantiles:
    """The forecast of each row in EUR/MWh: P10, the median (the point forecast) and P90."""

    low: Floats
    median: Floats
    high: Floats


@dataclass(frozen=True)
class Ensemble:
    """The scaling and the networks of a fitted DDNN, and the epochs each network trained."""

    inputs: RobustAsinh
    target: RobustAsinh
    networks: tuple[Network, ...]
    epochs: tuple[int, ...]

    def quantiles(self, features: Floats, slots: Ints) -> Quantiles:
        """Return the forecast of each row of ``features`` for its slot.

        The members' quantiles are averaged in the transformed price, then transformed back.
        Raises ``TrainingDivergedError`` if a forecast is not a finite number.
        """
        x = transform_inputs(self.inputs, features)
        rows = np.arange(len(features))
        found = []
        for level in (LOW, MEDIAN, HIGH):
            mean = np.mean(
                [johnson_su_quantile(network(x), level) for network in self.networks], axis=0
            )
            found.append(self.target.inverse(mean)[rows, slots])
        if not all(np.isfinite(values).all() for values in found):
            msg = "a DDNN forecast is not a finite number"
            raise TrainingDivergedError(msg)
        return Quantiles(*found)

    def mean_epochs(self) -> float:
        """Return the mean over the members of the epochs of the weights they kept."""
        return float(np.mean(self.epochs))


def _by_day(features: Floats, target: Floats, slots: Ints, days: Ints) -> tuple[Floats, Floats]:
    """Return one row of inputs and one row of 96 prices per day, NaN where a slot has no price.

    ``days`` is the day of each row, and the inputs of a day are the same on all its rows. A slot
    with two rows (the repeated autumn hour) has the mean of the two prices, and a slot with none
    (the spring hour that does not exist) is NaN, as LEAR counts them.
    """
    unique, first, position = np.unique(days, return_index=True, return_inverse=True)
    flat = position * SLOTS_PER_DAY + slots
    size = len(unique) * SLOTS_PER_DAY
    counts = np.bincount(flat, minlength=size)
    sums = np.bincount(flat, weights=target, minlength=size)
    prices = np.where(counts > 0, sums / np.maximum(counts, 1), np.nan)
    return features[first], prices.reshape(len(unique), SLOTS_PER_DAY)


def fit_ensemble(features: Floats, target: Floats, slots: Ints, days: Ints) -> Ensemble:
    """Fit the ensemble on the rows ``features``, ``target``, ``slots`` and ``days``.

    One row per quarter-hour, with the day of each row. Only these rows are used: the scaling, the
    stopping days and the weights.
    """
    require_torch()
    from epp.models import ddnn_net  # noqa: PLC0415

    inputs, prices = _by_day(features, target, slots, days)
    scale_inputs = RobustAsinh.fit(inputs[:, : inputs.shape[1] - len(DOW_COLUMNS)])
    scale_target = RobustAsinh.fit(prices)
    x = transform_inputs(scale_inputs, inputs)
    y = scale_target.forward(prices)
    known = ~np.isnan(y)
    y = np.where(known, y, 0.0)
    members = [ddnn_net.train(x, y, known, SEED + member) for member in range(MEMBERS)]
    return Ensemble(
        scale_inputs,
        scale_target,
        tuple(network for network, _ in members),
        tuple(epochs for _, epochs in members),
    )
