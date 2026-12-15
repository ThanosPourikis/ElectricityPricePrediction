"""Ridge regression of the price, one model per Brussels hour, in several feature variants.

``SPECS`` is the only place that names the variants. Every model is a scikit-learn pipeline of a
``StandardScaler`` and a ``Ridge``, so the scaler is fitted on the rows the model is fitted on and
nothing else. The target is the price in EUR/MWh, not transformed.
"""

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Final

import numpy as np
import numpy.typing as npt
from sklearn.linear_model import Ridge
from sklearn.pipeline import Pipeline, make_pipeline
from sklearn.preprocessing import StandardScaler

# The first delivery day with data (HEnEx archive 2020, DEC-004).
HISTORY_START: Final = date(2020, 11, 1)
# The penalties tried before each block. The same one is used for every hour.
PENALTIES: Final = (0.1, 1.0, 10.0, 100.0, 1000.0, 10000.0)
SLOTS_PER_HOUR: Final = 4

Floats = npt.NDArray[np.float64]
Hours = dict[int, Pipeline]


def window_start(block_start: date, train_days: int | None) -> date:
    """Return the first training day of the block that starts on ``block_start``.

    The window is the ``train_days`` before the block, never before the history (None: all of it).
    """
    if train_days is None:
        return HISTORY_START
    return max(HISTORY_START, block_start - timedelta(days=train_days))


@dataclass(frozen=True)
class RidgeSpec:
    """The feature groups of a variant and how many days it trains on (None: all history)."""

    groups: tuple[str, ...]
    train_days: int | None

    def first_train_day(self, block_start: date) -> date:
        """Return the first training day of the block that starts on ``block_start``."""
        return window_start(block_start, self.train_days)


SPECS: Final = {
    "ridge": RidgeSpec(("base",), 365),
    "ridge_long": RidgeSpec(("base",), None),
    "ridge_weather": RidgeSpec(("base", "weather"), 365),
    "ridge_henex": RidgeSpec(("base", "henex"), 365),
    "ridge_requirements": RidgeSpec(("base", "requirements"), 365),
    "ridge_availability": RidgeSpec(("base", "availability"), 365),
    "ridge_full": RidgeSpec(("base", "weather", "henex", "requirements", "availability"), 365),
}


def fit_hours(
    features: Floats, target: Floats, slots: npt.NDArray[np.int_], penalty: float
) -> Hours:
    """Fit one scaler and Ridge per Brussels hour on the rows ``features``, ``target``."""
    hours = slots // SLOTS_PER_HOUR
    models: Hours = {}
    for hour in np.unique(hours):
        rows = hours == hour
        model = make_pipeline(StandardScaler(), Ridge(alpha=penalty))
        models[int(hour)] = model.fit(features[rows], target[rows])
    return models


def predict_hours(models: Hours, features: Floats, slots: npt.NDArray[np.int_]) -> Floats:
    """Return the forecast of each row, from the model of its Brussels hour."""
    hours = slots // SLOTS_PER_HOUR
    forecast = np.full(len(features), np.nan)
    for hour in np.unique(hours):
        rows = hours == hour
        forecast[rows] = models[int(hour)].predict(features[rows])
    return forecast
