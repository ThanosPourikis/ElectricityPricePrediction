"""LEAR: a Lasso on many lagged inputs, one model per quarter-hour slot of the day.

Lago et al. (2021) describe it. Each model has one training row per day: the inputs of
``epp.features_lear`` and the price of its slot. Prices, loads and RES forecasts are centred on
their median, divided by their MAD (scaled to a standard deviation) and passed through asinh.
The weekday dummies are left as they are. The penalty of each model is chosen by AIC with
``LassoLarsIC`` on its training rows, then a ``Lasso`` with that penalty is fitted, as in the
reference implementation. Everything is fitted on the training rows given to ``fit_slots`` and
nothing else. The forecast is transformed back to EUR/MWh.
"""

import warnings
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Final, Self

import numpy as np
import numpy.typing as npt
from sklearn.exceptions import ConvergenceWarning
from sklearn.linear_model import Lasso, LassoLarsIC, LinearRegression
from threadpoolctl import threadpool_limits

from epp.features_lear import DOW_COLUMNS
from epp.models.ridge import HISTORY_START

# Fewer complete training days than this is an error: the penalty by AIC needs more days than the
# 247 inputs, and a fit on a few more is noise.
MIN_TRAIN_DAYS: Final = 300
# The MAD of a normal distribution is 0.6745 times its standard deviation.
MAD_TO_STD: Final = 0.6745
# The iteration limit of the Lasso, as in the reference implementation.
LASSO_MAX_ITER: Final = 2500


Floats = npt.NDArray[np.float64]


@dataclass(frozen=True)
class LearSpec:
    """How many days a LEAR variant trains on."""

    train_days: int

    def first_train_day(self, block_start: date) -> date:
        """Return the first training day of the block that starts on ``block_start``."""
        return max(HISTORY_START, block_start - timedelta(days=self.train_days))


SPECS: Final = {
    "lear": LearSpec(730),
    "lear_short": LearSpec(365),
}


@dataclass(frozen=True)
class RobustAsinh:
    """Centre on the median, divide by the scaled MAD, then asinh, per column.

    A column with MAD 0 is centred only (its divisor is 1).
    """

    centre: Floats
    scale: Floats

    @classmethod
    def fit(cls, values: Floats) -> Self:
        """Fit the median and the scaled MAD of every column of ``values``."""
        centre = np.median(values, axis=0)
        mad = np.median(np.abs(values - centre), axis=0) / MAD_TO_STD
        return cls(centre, np.where(mad == 0.0, 1.0, mad))

    def forward(self, values: Floats) -> Floats:
        """Return the transformed ``values``."""
        return np.asarray(np.arcsinh((values - self.centre) / self.scale), dtype=np.float64)

    def inverse(self, values: Floats) -> Floats:
        """Return the ``values`` that ``forward`` turns into ``values``."""
        return np.asarray(np.sinh(values) * self.scale + self.centre, dtype=np.float64)


@dataclass(frozen=True)
class SlotModel:
    """The transforms and the linear weights of one slot."""

    inputs: RobustAsinh
    target: RobustAsinh
    weights: Floats
    intercept: float

    def predict(self, features: Floats) -> Floats:
        """Return the forecast in EUR/MWh of each row of ``features``."""
        z = _transform(self.inputs, features) @ self.weights + self.intercept
        return self.target.inverse(z[:, None])[:, 0]


Slots = dict[int, SlotModel]


def _transform(inputs: RobustAsinh, features: Floats) -> Floats:
    """Scale every column but the weekday dummies at the end."""
    split = features.shape[1] - len(DOW_COLUMNS)
    return np.hstack([inputs.forward(features[:, :split]), features[:, split:]])


def _solve_slot(centred_x: Floats, centred_y: Floats, gram: Floats, noise: float) -> Floats:
    """Return the weights of the Lasso of one slot, with its penalty chosen by AIC.

    ``centred_x`` and ``gram`` (its Gram matrix) are shared by the slots, ``centred_y`` and
    ``noise`` (the noise variance of the AIC) are the slot's.
    """
    ic = LassoLarsIC(criterion="aic", precompute=gram, noise_variance=noise)
    alpha = float(ic.fit(centred_x, centred_y).alpha_)
    with warnings.catch_warnings():
        # On strongly correlated inputs, as the hourly lags are, coordinate descent stops at its
        # iteration limit with the gap just above its tolerance. On generated correlated inputs a
        # fit run to a gap of 1e-8 forecasts within 2% to 5% of the spread of the target. Only
        # this warning of the Lasso is silenced.
        warnings.filterwarnings(
            "ignore", message="Objective did not converge", category=ConvergenceWarning
        )
        lasso = Lasso(alpha=alpha, fit_intercept=False, precompute=gram, max_iter=LASSO_MAX_ITER)
        lasso.fit(centred_x, centred_y)
    return np.asarray(lasso.coef_, dtype=np.float64)


def _fit_group(features: Floats, targets: Floats) -> list[SlotModel]:
    """Fit the slots that train on the same days, one per column of ``targets``.

    ``features`` has one row per day. The transformed inputs, their Gram matrix and the least
    squares fit that gives the noise variance of the AIC are the same for every slot, so they are
    computed once. Only the target, the path of ``LassoLarsIC`` and the ``Lasso`` are per slot.
    """
    split = features.shape[1] - len(DOW_COLUMNS)
    inputs = RobustAsinh.fit(features[:, :split])
    scaled = RobustAsinh.fit(targets)
    x = _transform(inputs, features)
    y = scaled.forward(targets)
    x_mean, y_mean = x.mean(axis=0), y.mean(axis=0)
    centred_x, centred_y = x - x_mean, y - y_mean
    gram = centred_x.T @ centred_x
    days, width = centred_x.shape
    if days <= width + 1:
        msg = f"{days} training days are too few for {width} inputs"
        raise ValueError(msg)
    # What LassoLarsIC does for one target, for all of them with one fit.
    residuals = centred_y - LinearRegression(fit_intercept=False).fit(centred_x, centred_y).predict(
        centred_x
    )
    noise = np.sum(residuals**2, axis=0) / (days - width - 1)
    # The path is many small steps, where several BLAS threads only wait for each other: one thread
    # is about 1.5 times faster here than all cores.
    with threadpool_limits(1):
        weights = [
            _solve_slot(centred_x, centred_y[:, slot], gram, float(noise[slot]))
            for slot in range(targets.shape[1])
        ]
    return [
        SlotModel(
            inputs,
            RobustAsinh(scaled.centre[slot : slot + 1], scaled.scale[slot : slot + 1]),
            weight,
            float(y_mean[slot] - x_mean @ weight),
        )
        for slot, weight in enumerate(weights)
    ]


def fit_slots(
    features: Floats, target: Floats, slots: npt.NDArray[np.int_], days: npt.NDArray[np.int_]
) -> Slots:
    """Fit one model per slot on the rows ``features``, ``target``, with one row per day.

    ``days`` is the day of each row, and the inputs of a day are the same on all its rows. A day
    with two rows of a slot (the repeated autumn hour) counts once, with the mean of the two
    prices. The slots that train on the same days (all but those around a clock change) are
    fitted together.
    """
    groups: dict[bytes, tuple[Floats, list[int], list[Floats]]] = {}
    for slot in np.unique(slots):
        rows = np.flatnonzero(slots == slot)
        trained, first, position = np.unique(days[rows], return_index=True, return_inverse=True)
        mean_target = np.bincount(position, weights=target[rows]) / np.bincount(position)
        _, slot_ids, columns = groups.setdefault(trained.tobytes(), (features[rows[first]], [], []))
        slot_ids.append(int(slot))
        columns.append(mean_target)
    models: Slots = {}
    for group_features, slot_ids, columns in groups.values():
        fitted = _fit_group(group_features, np.column_stack(columns))
        models.update(zip(slot_ids, fitted, strict=True))
    return models


def predict_slots(models: Slots, features: Floats, slots: npt.NDArray[np.int_]) -> Floats:
    """Return the forecast of each row, from the model of its slot."""
    forecast = np.full(len(features), np.nan)
    for slot in np.unique(slots):
        rows = slots == slot
        forecast[rows] = models[int(slot)].predict(features[rows])
    return forecast


def mean_kept(models: Slots) -> float:
    """Return the mean over the slots of the number of inputs the Lasso kept (non-zero weight)."""
    return float(np.mean([np.count_nonzero(model.weights) for model in models.values()]))
