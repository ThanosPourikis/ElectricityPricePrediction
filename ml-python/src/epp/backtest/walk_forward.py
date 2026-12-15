"""Walk-forward forecasts of a Ridge variant: retrained every 7 days, penalty chosen before each.

The days are cut in blocks of 7 from the first one. Before the block that starts on W, the model
is fitted on the complete days that end on W-1. Complete means every feature of the variant and
the target are known for every quarter-hour of the day. The block itself is never used, not for
the penalty either.
"""

import logging
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Final

import numpy as np
import numpy.typing as npt
import pandas as pd

from epp.errors import EppError
from epp.features import feature_columns
from epp.models.ridge import PENALTIES, RidgeSpec, fit_hours, predict_hours

logger = logging.getLogger(__name__)

BLOCK_DAYS: Final = 7
# The penalty is chosen on this many days before the block.
TUNE_DAYS: Final = 28
MIN_TRAIN_DAYS: Final = 90


class TooFewTrainingDaysError(EppError):
    """A model has too few complete days to be trained before a block."""


@dataclass(frozen=True)
class WalkForwardResult:
    """The forecasts of one variant, its fallback days, and per block the penalty and the number
    of complete training days."""

    forecasts: pd.DataFrame
    fallback_days: list[date]
    penalties: list[tuple[date, float]]
    training_days: list[tuple[date, int]]


def _choose_penalty(
    features: npt.NDArray[np.float64],
    target: npt.NDArray[np.float64],
    slots: npt.NDArray[np.int_],
    days: npt.NDArray[np.int_],
    split: int,
) -> float:
    """Return the penalty with the lowest MAE on the days from ``split``, fitted on those before.

    Ties go to the smaller penalty.
    """
    fit, check = days < split, days >= split
    errors = []
    for penalty in PENALTIES:
        models = fit_hours(features[fit], target[fit], slots[fit], penalty)
        forecast = predict_hours(models, features[check], slots[check])
        errors.append(float(np.abs(forecast - target[check]).mean()))
    return PENALTIES[int(np.argmin(errors))]


def walk_forward(
    name: str,
    spec: RidgeSpec,
    frame: pd.DataFrame,
    first: date,
    end: date,
) -> WalkForwardResult:
    """Forecast the days ``[first, end)`` of ``frame`` with the variant ``spec``.

    ``frame`` has ``day`` (sorted), ``ts_utc``, ``slot``, the features, ``target`` and ``fallback``
    (the forecast to use instead), and covers the training days too. A day with a NaN in a feature
    of the variant gets ``fallback`` and is listed in ``fallback_days``. Raises
    ``TooFewTrainingDaysError`` if a block has fewer than ``MIN_TRAIN_DAYS`` complete days.
    """
    features = frame[feature_columns(spec.groups)].to_numpy(dtype=np.float64)
    target = frame["target"].to_numpy(dtype=np.float64)
    slots = frame["slot"].to_numpy(dtype=np.int_)
    days = np.array([day.toordinal() for day in frame["day"]], dtype=np.int_)
    known = ~np.isnan(features).any(axis=1)
    complete = known & ~np.isnan(target)
    # Row flags per day: a day counts only if all its rows do.
    _, position = np.unique(days, return_inverse=True)
    day_known = np.bincount(position, weights=~known) == 0
    day_complete = np.bincount(position, weights=~complete) == 0
    pieces: list[pd.DataFrame] = []
    fallback_days: list[date] = []
    penalties: list[tuple[date, float]] = []
    training_days: list[tuple[date, int]] = []
    for start in (first + timedelta(days=n) for n in range(0, (end - first).days, BLOCK_DAYS)):
        stop = min(start + timedelta(days=BLOCK_DAYS), end)
        w, lowest = start.toordinal(), spec.first_train_day(start).toordinal()
        train = np.flatnonzero(day_complete[position] & (days >= lowest) & (days < w))
        train_days = len(np.unique(days[train]))
        if train_days < MIN_TRAIN_DAYS or days[train].max() < w - TUNE_DAYS:
            msg = (
                f"{name}: {train_days} complete training days before {start}, "
                f"at least {MIN_TRAIN_DAYS} are needed, and one in the {TUNE_DAYS} days before"
            )
            raise TooFewTrainingDaysError(msg)
        penalty = _choose_penalty(
            features[train], target[train], slots[train], days[train], w - TUNE_DAYS
        )
        models = fit_hours(features[train], target[train], slots[train], penalty)
        penalties.append((start, penalty))
        training_days.append((start, train_days))
        rows = np.flatnonzero((days >= w) & (days < stop.toordinal()))
        usable = day_known[position[rows]]
        piece = frame.iloc[rows][["day", "ts_utc"]].copy()
        piece[name] = np.nan
        piece.loc[usable, name] = predict_hours(models, features[rows[usable]], slots[rows[usable]])
        piece.loc[~usable, name] = frame["fallback"].iloc[rows[~usable]].to_numpy()
        fallback_days.extend(sorted(set(piece.loc[~usable, "day"])))
        pieces.append(piece)
    if fallback_days:
        logger.warning(
            "%s: %d days have a missing feature and use the EPF naive forecast, the first is %s",
            name,
            len(fallback_days),
            fallback_days[0],
            extra={"model": name, "days": len(fallback_days)},
        )
    return WalkForwardResult(
        pd.concat(pieces, ignore_index=True), fallback_days, penalties, training_days
    )
