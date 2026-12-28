"""XGBoost and LightGBM: one model of the price for every quarter-hour of the day.

Unlike Ridge and LEAR there is one model for all slots. Its inputs are the columns of the feature
groups of the variant and the slot of the day as a number. The target is the price in EUR/MWh,
not transformed, and the objective is the absolute error in both libraries, because the MAE is the
score. The settings are fixed (named constants below), set once and not tuned on any result. Only
the number of trees is chosen before each block: fit on the training days up to the 28 days before
the block, stop early on those 28 days, then refit on all training days with that number of trees.
Nothing of the block is used. The same input gives the same forecast: fixed seed, fixed thread
count and the deterministic settings of the libraries.
"""

from dataclasses import dataclass
from datetime import date
from typing import Final, Literal, TypedDict

import lightgbm
import numpy as np
import numpy.typing as npt
from lightgbm.sklearn import LGBMRegressor
from xgboost.sklearn import XGBRegressor

from epp.models import ridge
from epp.models.ridge import window_start

LEARNING_RATE: Final = 0.05
LEAVES: Final = 31
# Rows a leaf must hold: about 0.15% of the 70,000 rows of 730 days.
MIN_LEAF_ROWS: Final = 100
# The share of the rows of each tree, and of the columns of each tree.
SAMPLE_SHARE: Final = 0.8
# Upper limit of the number of trees, and how many more trees without a better MAE end the search.
MAX_TREES: Final = 2000
PATIENCE: Final = 50
SEED: Final = 0
THREADS: Final = 4
TRAIN_DAYS: Final = 730

Library = Literal["xgboost", "lightgbm"]
Floats = npt.NDArray[np.float64]
Model = XGBRegressor | LGBMRegressor


class _XgboostSettings(TypedDict):
    objective: str
    eval_metric: str
    tree_method: Literal["hist"]
    grow_policy: Literal["lossguide"]
    max_depth: int
    max_leaves: int
    learning_rate: float
    min_child_weight: float
    subsample: float
    colsample_bytree: float
    random_state: int
    n_jobs: int


class _LightgbmSettings(TypedDict):
    objective: str
    metric: str
    num_leaves: int
    learning_rate: float
    min_child_samples: int
    subsample: float
    subsample_freq: int
    colsample_bytree: float
    random_state: int
    n_jobs: int
    deterministic: bool
    force_row_wise: bool
    verbose: int


XGBOOST: Final[_XgboostSettings] = {
    "objective": "reg:absoluteerror",
    "eval_metric": "mae",
    "tree_method": "hist",
    "grow_policy": "lossguide",
    "max_depth": 0,
    "max_leaves": LEAVES,
    "learning_rate": LEARNING_RATE,
    "min_child_weight": MIN_LEAF_ROWS,
    "subsample": SAMPLE_SHARE,
    "colsample_bytree": SAMPLE_SHARE,
    "random_state": SEED,
    "n_jobs": THREADS,
}
LIGHTGBM: Final[_LightgbmSettings] = {
    "objective": "l1",
    "metric": "l1",
    "num_leaves": LEAVES,
    "learning_rate": LEARNING_RATE,
    "min_child_samples": MIN_LEAF_ROWS,
    "subsample": SAMPLE_SHARE,
    "subsample_freq": 1,
    "colsample_bytree": SAMPLE_SHARE,
    "random_state": SEED,
    "n_jobs": THREADS,
    "deterministic": True,
    "force_row_wise": True,
    "verbose": -1,
}


@dataclass(frozen=True)
class TreeSpec:
    """The library and feature groups of a variant, and how many days it trains on."""

    library: Library
    groups: tuple[str, ...]
    train_days: int

    def first_train_day(self, block_start: date) -> date:
        """Return the first training day of the block that starts on ``block_start``."""
        return window_start(block_start, self.train_days)


SPECS: Final = {
    "xgboost": TreeSpec("xgboost", ("base",), TRAIN_DAYS),
    "lightgbm": TreeSpec("lightgbm", ("base",), TRAIN_DAYS),
    "xgboost_henex": TreeSpec("xgboost", ("base", "henex"), TRAIN_DAYS),
    "lightgbm_henex": TreeSpec("lightgbm", ("base", "henex"), TRAIN_DAYS),
    "xgboost_full": TreeSpec("xgboost", ridge.SPECS["ridge_full"].groups, TRAIN_DAYS),
    "lightgbm_full": TreeSpec("lightgbm", ridge.SPECS["ridge_full"].groups, TRAIN_DAYS),
}


def settings(spec: TreeSpec) -> dict[str, object]:
    """Return every fixed setting of the library of ``spec``, for the record of a run."""
    fixed = XGBOOST if spec.library == "xgboost" else LIGHTGBM
    return {**fixed, "max_trees": MAX_TREES, "patience": PATIENCE}


@dataclass(frozen=True)
class Forest:
    """A fitted model and the number of trees it has."""

    model: Model
    trees: int

    def predict(self, features: Floats, slots: npt.NDArray[np.int_]) -> Floats:
        """Return the forecast in EUR/MWh of each row."""
        return np.asarray(self.model.predict(_inputs(features, slots)), dtype=np.float64)


def _inputs(features: Floats, slots: npt.NDArray[np.int_]) -> Floats:
    """Return the feature columns and the slot of the day as one more column."""
    return np.column_stack([features, slots]).astype(np.float64)


def _make(library: Library, trees: int, *, early_stopping: bool) -> Model:
    """Return an unfitted model of ``trees`` trees (XGBoost needs to know about the search here)."""
    if library == "xgboost":
        patience = PATIENCE if early_stopping else None
        return XGBRegressor(**XGBOOST, n_estimators=trees, early_stopping_rounds=patience)
    return LGBMRegressor(**LIGHTGBM, n_estimators=trees)


def choose_trees(library: Library, fit: tuple[Floats, Floats], check: tuple[Floats, Floats]) -> int:
    """Return the number of trees with the lowest MAE on ``check``, fitted on ``fit``.

    Each is a pair of inputs and target. The search stops ``PATIENCE`` trees after the best, or at
    ``MAX_TREES``.
    """
    model = _make(library, MAX_TREES, early_stopping=True)
    if isinstance(model, XGBRegressor):
        model.fit(*fit, eval_set=[check], verbose=False)
        return int(model.best_iteration) + 1
    model.fit(
        *fit,
        eval_X=check[0],
        eval_y=check[1],
        callbacks=[lightgbm.early_stopping(PATIENCE, verbose=False)],
    )
    return int(model.best_iteration_)


def fit_forest(
    library: Library,
    features: Floats,
    target: Floats,
    slots: npt.NDArray[np.int_],
    early: npt.NDArray[np.bool_],
) -> Forest:
    """Fit a model on the rows ``features``, ``target`` and ``slots``.

    The number of trees is chosen on the rows flagged in ``early`` with a model fitted on the
    others, and then all rows are fitted with it.
    """
    inputs = _inputs(features, slots)
    trees = choose_trees(library, (inputs[~early], target[~early]), (inputs[early], target[early]))
    model = _make(library, trees, early_stopping=False)
    model.fit(inputs, target)
    return Forest(model, trees)
