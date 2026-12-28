"""Walk-forward forecasts of a Ridge, LEAR, tree, DDNN, Chronos-2 or TabPFN-2 variant.

The trained models are retrained every 7 days.

The days are cut in blocks of 7 from the first one. Before the block that starts on W, the model
is fitted on the complete days that end on W-1. Complete means every feature of the variant and
the target are known for every quarter-hour of the day. The block itself is never used, not for
the penalty either. The blocks, the training window, the completeness and the fallback are the
same for the families. Only the fit and the predict of a family differ (``_plan``). Chronos-2 is
not fitted: it forecasts each day from the 84 days before it, and the fallback is the same. TabPFN-2
is not fitted either: it forecasts each day from a context of the 365 days before it, but the
complete days of that window count as training days, as for Ridge. An average of pretrained models
is not walked forward: ``average`` computes it from the runs of its members.
"""

import logging
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Final

import numpy as np
import numpy.typing as npt
import pandas as pd

from epp.errors import EppError
from epp.features import PRICE_COLUMNS, feature_columns
from epp.features_lear import COLUMNS as LEAR_COLUMNS
from epp.models import Spec, chronos, ddnn, lear, tabpfn, trees
from epp.models.average import AverageSpec
from epp.models.ridge import PENALTIES, fit_hours, predict_hours

logger = logging.getLogger(__name__)

BLOCK_DAYS: Final = 7
# The Ridge penalty and the number of trees are chosen on this many days before the block.
TUNE_DAYS: Final = 28
MIN_TRAIN_DAYS: Final = 90

Floats = npt.NDArray[np.float64]
Ints = npt.NDArray[np.int_]


class TooFewTrainingDaysError(EppError):
    """A model has too few complete days to be trained before a block."""


class AverageRowsError(EppError):
    """The members of an average do not forecast the same rows."""


@dataclass(frozen=True)
class WalkForwardResult:
    """The forecasts of one variant, the days that fell back, and what each block chose.

    ``penalties`` (Ridge) holds the penalty of each block, ``kept_inputs`` (LEAR) the mean number
    of inputs the slot models kept, ``trees`` (XGBoost, LightGBM) the number of trees and
    ``epochs`` (DDNN) the mean number of epochs of the members. The ones that do not apply to the
    variant are empty. A DDNN, Chronos-2 and TabPFN-2 have bands of their own: ``forecasts`` has
    ``<name>_p10`` and ``<name>_p90`` columns, NaN on the days that fell back.
    ``training_days`` holds the number of complete training days of each block (empty for
    Chronos-2, which is not trained).
    """

    forecasts: pd.DataFrame
    fallback_days: list[date]
    penalties: list[tuple[date, float]]
    training_days: list[tuple[date, int]]
    kept_inputs: list[tuple[date, float]]
    trees: list[tuple[date, int]]
    epochs: list[tuple[date, float]]


@dataclass(frozen=True)
class _Fit:
    """A model fitted before a block: its predict, and what the fit chose."""

    predict: Callable[[Floats, Ints], Floats]
    penalty: float | None = None
    kept: float | None = None
    trees: int | None = None
    epochs: float | None = None
    # P10 and P90 of the model itself, if it has them.
    band: Callable[[Floats, Ints], tuple[Floats, Floats]] | None = None
    # A model that reads the rows before each day (Chronos-2, TabPFN-2) forecasts the rows, given
    # by their positions in the frame, instead of ``predict``: P10, P50 and P90 of each.
    days: Callable[[Ints], tuple[Floats, Floats, Floats]] | None = None


# Fits a model on the rows of the training days (features, target, slots, days) before the block
# that starts on the given day ordinal.
_Fitter = Callable[[Floats, Floats, Ints, Ints, int], _Fit]


@dataclass(frozen=True)
class _Plan:
    """What differs between the families: the inputs, the days they need and the fit."""

    columns: list[str]
    minimum: int
    # Days before the block of which one must be complete (0: no such rule).
    recent: int
    # None: the model is not fitted but reads the rows before each day (``_day_fitter``).
    fit: _Fitter | None
    # Whether the complete days of the window are the training days of the model (not Chronos-2).
    trained: bool = True


def _choose_penalty(features: Floats, target: Floats, slots: Ints, days: Ints, split: int) -> float:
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


def _fit_ridge(features: Floats, target: Floats, slots: Ints, days: Ints, start: int) -> _Fit:
    penalty = _choose_penalty(features, target, slots, days, start - TUNE_DAYS)
    models = fit_hours(features, target, slots, penalty)
    return _Fit(lambda x, s: predict_hours(models, x, s), penalty=penalty)


def _fit_lear(features: Floats, target: Floats, slots: Ints, days: Ints, _start: int) -> _Fit:
    models = lear.fit_slots(features, target, slots, days)
    return _Fit(lambda x, s: lear.predict_slots(models, x, s), kept=lear.mean_kept(models))


def _fit_ddnn(features: Floats, target: Floats, slots: Ints, days: Ints, _start: int) -> _Fit:
    ensemble = ddnn.fit_ensemble(features, target, slots, days)

    def band(x: Floats, s: Ints) -> tuple[Floats, Floats]:
        quantiles = ensemble.quantiles(x, s)
        return quantiles.low, quantiles.high

    return _Fit(
        lambda x, s: ensemble.quantiles(x, s).median,
        epochs=ensemble.mean_epochs(),
        band=band,
    )


def _by_rows(_features: Floats, _slots: Ints) -> Floats:
    msg = "this model forecasts whole days, not rows"
    raise TypeError(msg)


@dataclass(frozen=True)
class Loaders:
    """How the two pretrained models are obtained: by default, loaded on this machine."""

    # Looked up when called, so a test can replace the load functions.
    pipeline: Callable[[], chronos.Pipeline] = lambda: chronos.load_pipeline()  # noqa: PLW0108
    regressor: Callable[[], tabpfn.Regressor] = lambda: tabpfn.load_regressor()  # noqa: PLW0108


LOCAL: Final = Loaders()


def _chronos_fitter(  # noqa: PLR0913, PLR0917
    name: str,
    features: Floats,
    target: Floats,
    days: Ints,
    columns: list[str],
    loaders: Loaders,
) -> _Fitter:
    """Return the "fit" of Chronos-2: no training, a forecast of each day from the rows before it.

    ``features`` and ``target`` are those of the whole frame, ``days`` the day of each row. Raises
    ``TooFewTrainingDaysError`` for a block with fewer than ``chronos.CONTEXT`` quarter-hours
    before it.
    """

    def fit(_x: Floats, _y: Floats, _slots: Ints, _days: Ints, start: int) -> _Fit:
        before = int(np.searchsorted(days, start))
        if before < chronos.CONTEXT:
            msg = (
                f"{name}: {before} quarter-hours of history before {date.fromordinal(start)}, "
                f"{chronos.CONTEXT} ({chronos.CONTEXT_DAYS} days) are needed"
            )
            raise TooFewTrainingDaysError(msg)
        pipeline = loaders.pipeline()

        def forecast(rows: Ints) -> tuple[Floats, Floats, Floats]:
            found = np.empty((len(rows), len(chronos.QUANTILES)))
            for day in np.unique(days[rows]):
                mine = days[rows] == day
                first = int(rows[mine][0])
                last = first + int(mine.sum())
                found[mine] = chronos.forecast_day(
                    pipeline,
                    features[first - chronos.CONTEXT : first],
                    target[first - chronos.CONTEXT : first],
                    features[first:last],
                    columns,
                )
            return found[:, 0], found[:, 1], found[:, 2]

        return _Fit(_by_rows, days=forecast)

    return fit


def _tabpfn_fitter(
    features: Floats, target: Floats, slots: Ints, days: Ints, loaders: Loaders
) -> _Fitter:
    """Return the "fit" of TabPFN-2: a context of the rows before each day, no training.

    ``features`` and ``target`` are those of the whole frame, ``slots`` and ``days`` the slot and
    the day of each row. The context of a day is ``tabpfn.context_rows`` and its inputs are the
    feature columns and the slot.
    """
    inputs = np.asarray(np.column_stack([features, slots]), dtype=np.float64)

    def fit(_x: Floats, _y: Floats, _slots: Ints, _days: Ints, _start: int) -> _Fit:
        regressor = loaders.regressor()

        def forecast(rows: Ints) -> tuple[Floats, Floats, Floats]:
            found = np.empty((len(rows), len(tabpfn.QUANTILES)))
            for day in np.unique(days[rows]):
                mine = days[rows] == day
                first = int(rows[mine][0])
                last = first + int(mine.sum())
                context = tabpfn.context_rows(days, slots, target, first)
                found[mine] = tabpfn.forecast_day(
                    regressor, inputs[context], target[context], inputs[first:last]
                )
            return found[:, 0], found[:, 1], found[:, 2]

        return _Fit(_by_rows, days=forecast)

    return fit


def _day_fitter(
    name: str,
    spec: Spec,
    columns: list[str],
    frame: tuple[Floats, Floats, Ints, Ints],
    loaders: Loaders,
) -> _Fitter:
    """Return the "fit" of a model that reads the rows before each day instead of being fitted.

    ``frame`` is the features, the target, the slots and the days of the whole frame.
    """
    features, target, slots, days = frame
    if isinstance(spec, tabpfn.TabpfnSpec):
        return _tabpfn_fitter(features, target, slots, days, loaders)
    return _chronos_fitter(name, features, target, days, columns, loaders)


def _trees_fitter(library: trees.Library) -> _Fitter:
    def fit(features: Floats, target: Floats, slots: Ints, days: Ints, start: int) -> _Fit:
        forest = trees.fit_forest(library, features, target, slots, days >= start - TUNE_DAYS)
        return _Fit(forest.predict, trees=forest.trees)

    return fit


def _plan(spec: Spec) -> _Plan:
    """Return what the family of ``spec`` needs (an average is not walked forward: ``average``)."""
    if isinstance(spec, AverageSpec):
        msg = "an average is computed from the runs of its members, it is not walked forward"
        raise TypeError(msg)
    if isinstance(spec, lear.LearSpec):
        return _Plan(list(LEAR_COLUMNS), lear.MIN_TRAIN_DAYS, 0, _fit_lear)
    if isinstance(spec, ddnn.DdnnSpec):
        return _Plan(list(LEAR_COLUMNS), ddnn.MIN_TRAIN_DAYS, 0, _fit_ddnn)
    columns = feature_columns(spec.groups)
    if isinstance(spec, chronos.ChronosSpec):
        # It sees the prices itself: the price columns are not covariates.
        return _Plan([c for c in columns if c not in PRICE_COLUMNS], 0, 0, None, trained=False)
    if isinstance(spec, tabpfn.TabpfnSpec):
        return _Plan(columns, MIN_TRAIN_DAYS, 0, None)
    if isinstance(spec, trees.TreeSpec):
        return _Plan(columns, MIN_TRAIN_DAYS, TUNE_DAYS, _trees_fitter(spec.library))
    return _Plan(columns, MIN_TRAIN_DAYS, TUNE_DAYS, _fit_ridge)


def _forecast_block(  # noqa: PLR0913
    name: str,
    frame: pd.DataFrame,
    fitted: _Fit,
    *,
    features: Floats,
    slots: Ints,
    rows: Ints,
    usable: npt.NDArray[np.bool_],
) -> pd.DataFrame:
    """Return the forecasts of ``rows``: the fit where ``usable``, else the fallback.

    A model with a band of its own has ``<name>_p10`` and ``<name>_p90`` too, NaN on the fallback
    days: ``add_bands`` gives those the band of the EPF naive forecast.
    """
    piece = frame.iloc[rows][["day", "ts_utc"]].copy()
    piece[name] = np.nan
    band: tuple[Floats, Floats] | None = None
    if fitted.days is not None:
        low, median, high = fitted.days(rows[usable])
        band = (low, high)
    else:
        median = fitted.predict(features[rows[usable]], slots[rows[usable]])
        if fitted.band is not None:
            band = fitted.band(features[rows[usable]], slots[rows[usable]])
    piece.loc[usable, name] = median
    piece.loc[~usable, name] = frame["fallback"].iloc[rows[~usable]].to_numpy()
    if band is not None:
        columns = [f"{name}_p10", f"{name}_p90"]
        piece[columns] = np.nan
        piece.loc[usable, columns] = np.column_stack(band)
    return piece


def _log_progress(name: str, block: tuple[int, int], start: date, began: float) -> None:
    """Log that block ``done`` of ``total`` (``block``), from ``start``, is done, and the time left.

    ``began`` is the ``time.monotonic()`` of the start of the walk-forward. The time left assumes
    the blocks still to come take as long as the ones done.
    """
    done, total = block
    elapsed = time.monotonic() - began
    logger.info(
        "%s: block %d of %d (from %s) done, %.0f s so far, about %.0f s left",
        name,
        done,
        total,
        start,
        elapsed,
        elapsed / done * (total - done),
        extra={"model": name, "block": done, "blocks": total},
    )


def walk_forward(  # noqa: PLR0913, PLR0917
    name: str,
    spec: Spec,
    frame: pd.DataFrame,
    first: date,
    end: date,
    loaders: Loaders = LOCAL,
) -> WalkForwardResult:
    """Forecast the days ``[first, end)`` of ``frame`` with the variant ``spec``.

    ``frame`` has ``day`` (sorted), ``ts_utc``, ``slot``, the features, ``target`` and ``fallback``
    (the forecast to use instead), and covers the training days too. A day with a NaN in a feature
    of the variant gets ``fallback`` and is listed in ``fallback_days``. Raises
    ``TooFewTrainingDaysError`` if a block has too few complete days: for Ridge fewer than
    ``MIN_TRAIN_DAYS`` or none in the ``TUNE_DAYS`` before it (the same for the trees), for LEAR
    fewer than ``lear.MIN_TRAIN_DAYS`` (the same for the DDNN), for Chronos-2 fewer than
    ``chronos.CONTEXT`` quarter-hours of ``frame`` before the block, for TabPFN-2 fewer than
    ``MIN_TRAIN_DAYS`` complete days in the 365 before it.
    """
    plan = _plan(spec)
    features = frame[plan.columns].to_numpy(dtype=np.float64)
    target = frame["target"].to_numpy(dtype=np.float64)
    days = np.array([day.toordinal() for day in frame["day"]], dtype=np.int_)
    slots = frame["slot"].to_numpy(dtype=np.int_)
    fit_block = plan.fit or _day_fitter(
        name, spec, plan.columns, (features, target, slots, days), loaders
    )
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
    kept_inputs: list[tuple[date, float]] = []
    tree_counts: list[tuple[date, int]] = []
    epoch_counts: list[tuple[date, float]] = []
    starts = [first + timedelta(days=n) for n in range(0, (end - first).days, BLOCK_DAYS)]
    began = time.monotonic()
    for done, start in enumerate(starts, start=1):
        stop = min(start + timedelta(days=BLOCK_DAYS), end)
        w, lowest = start.toordinal(), spec.first_train_day(start).toordinal()
        train = np.flatnonzero(day_complete[position] & (days >= lowest) & (days < w))
        train_days = len(np.unique(days[train]))
        if train_days < plan.minimum or (plan.recent and days[train].max() < w - plan.recent):
            needs = f"at least {plan.minimum} are needed"
            if plan.recent:
                needs += f", and one in the {plan.recent} days before"
            msg = f"{name}: {train_days} complete training days before {start}, {needs}"
            raise TooFewTrainingDaysError(msg)
        if plan.trained:
            training_days.append((start, train_days))
        fitted = fit_block(features[train], target[train], slots[train], days[train], w)
        if fitted.penalty is not None:
            penalties.append((start, fitted.penalty))
        if fitted.kept is not None:
            kept_inputs.append((start, fitted.kept))
        if fitted.trees is not None:
            tree_counts.append((start, fitted.trees))
        if fitted.epochs is not None:
            epoch_counts.append((start, fitted.epochs))
        rows = np.flatnonzero((days >= w) & (days < stop.toordinal()))
        usable = day_known[position[rows]]
        piece = _forecast_block(
            name, frame, fitted, features=features, slots=slots, rows=rows, usable=usable
        )
        fallback_days.extend(sorted(set(piece.loc[~usable, "day"])))
        pieces.append(piece)
        _log_progress(name, (done, len(starts)), start, began)
    if fallback_days:
        logger.warning(
            "%s: %d days have a missing feature and use the EPF naive forecast, the first is %s",
            name,
            len(fallback_days),
            fallback_days[0],
            extra={"model": name, "days": len(fallback_days)},
        )
    return WalkForwardResult(
        pd.concat(pieces, ignore_index=True),
        fallback_days,
        penalties,
        training_days,
        kept_inputs,
        tree_counts,
        epoch_counts,
    )


def average(
    name: str, spec: AverageSpec, runs: Mapping[str, WalkForwardResult]
) -> WalkForwardResult:
    """Return the equal-weight average of the members of ``spec``, from their runs.

    Every member has a band: ``<member>_p10`` and ``<member>_p90``, NaN on its fallback days. The
    members must cover the same ``day`` and ``ts_utc`` rows, or ``AverageRowsError`` is raised. For
    each day the forecast and the band are the means over the members that did not fall back on it
    (a mean of sorted quantiles stays sorted). A day on which every member fell back gets the
    forecast of the first member (the EPF naive forecast) and no band, and is a fallback day of the
    average: ``add_bands`` gives it the band of the EPF naive forecast.
    """
    keys = ["day", "ts_utc"]
    frames = [runs[member].forecasts.set_index(keys).sort_index() for member in spec.members]
    for member, frame in zip(spec.members, frames, strict=True):
        if not frame.index.equals(frames[0].index):
            msg = f"{name}: {member} and {spec.members[0]} do not forecast the same rows"
            raise AverageRowsError(msg)
    days = frames[0].index.get_level_values("day")
    fell_back = np.array([days.isin(runs[member].fallback_days) for member in spec.members])
    kept = ~fell_back
    count = kept.sum(axis=0)
    result = pd.DataFrame(index=frames[0].index)
    for suffix in ("", "_p10", "_p90"):
        values = np.array(
            [frame[member + suffix] for member, frame in zip(spec.members, frames, strict=True)]
        )
        mean = np.divide(
            np.where(kept, values, 0.0).sum(axis=0),
            count,
            out=np.full(len(days), np.nan),
            where=count > 0,
        )
        result[name + suffix] = mean
    first = frames[0][spec.members[0]].to_numpy()
    result[name] = np.where(count > 0, result[name], first)
    result = result.reset_index()
    fallback_days = sorted(set(result.loc[count == 0, "day"]))
    return WalkForwardResult(result, fallback_days, [], [], [], [], [])
