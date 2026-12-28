"""Forecast one delivery day with a model that needs no fit, and store it.

One computation gives more than the asked model: the members of an average and the baselines. All
of them are stored, each as a run of its own, so that every one can be scored on live days.

The forecast comes from the code of the backtest (``compute_forecasts``), so for the same data it
is the backtest's. A missing input follows the backtest's rule. If the model itself fails (its
weights cannot be loaded, or it raises an ``EppError``), the EPF naive forecast is stored instead,
marked ``fallback``, and the baselines. Any other exception is a programming error and is not
caught.

The two pretrained models can run on another machine (``on``). A ``RemoteForecastError`` then
propagates and nothing is stored, so the daily job can try again on this machine.
"""

import logging
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Final

import numpy as np
import pandas as pd

from epp.backtest import baselines
from epp.backtest.metrics import REFERENCE
from epp.backtest.provenance import git_state, lock_sha256, model_config
from epp.backtest.run import compute_forecasts
from epp.backtest.walk_forward import LOCAL, Loaders
from epp.config import ForecastOn, get_settings
from epp.errors import EppError, RemoteForecastError, StoreError
from epp.models import SPECS
from epp.models.average import AverageSpec
from epp.models.chronos import ChronosSpec
from epp.models.remote import Remote
from epp.models.tabpfn import TabpfnSpec
from epp.store.forecasts import ForecastRun, LiveForecastError, replace_forecasts
from epp.store.observations import Connection, Snapshot
from epp.timegrid import issue_time

logger = logging.getLogger(__name__)

# The models that need no fit and have a band of their own. There is no training job yet.
MODELS: Final = tuple(
    name for name, spec in SPECS.items() if isinstance(spec, ChronosSpec | TabpfnSpec | AverageSpec)
)


class UnsupportedModelError(EppError):
    """The model cannot be used for a daily forecast."""


class FutureIssueTimeError(EppError):
    """The issue time of the delivery day has not come yet."""


class NoForecastError(EppError):
    """Not even the EPF naive forecast can be made."""


@dataclass(frozen=True)
class ModelForecast:
    """The forecast of one model for one delivery day."""

    model: str
    # ``ts_utc``, ``p10``, ``p50`` and ``p90`` for every quarter-hour of the day.
    values: pd.DataFrame
    # The numbers are those of the EPF naive forecast, stored in place of the model's.
    fallback: bool
    # Whether they come from a run of the model (a baseline and the stored-in-place one do not).
    ran: bool


def forecast_values(
    snapshot: Snapshot, day: date, model: str, *, naive: bool = False, loaders: Loaders = LOCAL
) -> list[ModelForecast]:
    """Return the forecasts of ``day``: of ``model`` first, of its members, of the baselines.

    With ``naive`` the model is not run and its fallback is returned, as when it fails. A baseline
    or a member that has no value for every quarter-hour is left out; for ``model`` itself that is
    a ``NoForecastError``.
    """
    end = day + timedelta(days=1)
    result = None
    if not naive:
        try:
            result = compute_forecasts(snapshot, day, end, [model], live=True, loaders=loaders)
        except StoreError, RemoteForecastError:
            raise
        except EppError:
            logger.exception("%s cannot forecast %s, using the EPF naive forecast", model, day)
    # (stored as, column of the table, fallback, ran)
    if result is None:
        result = compute_forecasts(snapshot, day, end, live=True)
        wanted = [(model, REFERENCE, True, False)]
    else:
        runs = result.runs
        names = [model, *(name for name in runs if name != model)]
        wanted = [(name, name, day in runs[name].fallback_days, True) for name in names]
    wanted += [(name, name, False, False) for name in baselines.MODELS]
    table = result.table
    forecasts: list[ModelForecast] = []
    for name, column, fallback, ran in wanted:
        values = pd.DataFrame(
            {
                "ts_utc": table["ts_utc"],
                "p10": table[f"{column}_p10"],
                "p50": table[column],
                "p90": table[f"{column}_p90"],
            }
        )
        if values[["p10", "p50", "p90"]].isna().any(axis=None):
            if name == model:
                msg = (
                    f"{day}: no EPF naive forecast either, a reference price or its errors are "
                    "missing"
                )
                raise NoForecastError(msg)
            logger.warning("no %s forecast of %s is stored: values are missing", name, day)
            continue
        if fallback or column in baselines.MODELS:
            # The band of a baseline is made from its past errors, which can all be on one side of
            # it. It is widened to hold the forecast. A model's own band is never changed.
            values["p10"] = np.minimum(values["p10"], values["p50"])
            values["p90"] = np.maximum(values["p90"], values["p50"])
        forecasts.append(ModelForecast(name, values, fallback, ran))
    return forecasts


def run_forecast(
    conn: Connection,
    day: date,
    model: str,
    *,
    naive: bool = False,
    on: ForecastOn = "local",
) -> int:
    """Forecast the delivery day ``day`` with ``model`` and store it. Returns its run id.

    The members of an average and the baselines of the same computation are stored too, in one
    transaction. Only what was known at the issue time of ``day`` is read. A rerun replaces the
    rows of the same model and day, each model on its own: a stored run that must be kept stays
    and the others are still stored. ``LiveForecastError`` is raised, after that, only if the run
    of ``model`` is the kept one. With ``naive`` the model is not run: the EPF naive forecast is
    stored as its fallback. ``on`` is where the pretrained models run.
    """
    if model not in MODELS:
        msg = f"cannot forecast with {model!r}: choose one of {', '.join(MODELS)}"
        raise UnsupportedModelError(msg)
    issued = issue_time(day)
    now = datetime.now(UTC)
    if issued > now:
        msg = f"the forecast of {day} is issued at {issued.isoformat()}, which is in the future"
        raise FutureIssueTimeError(msg)
    remote = None if on == "local" else Remote(on, get_settings().forecast_ssh_host)
    loaders = LOCAL if remote is None else Loaders(remote.load_pipeline, remote.load_regressor)
    git = git_state()
    lock = lock_sha256()
    forecasts = forecast_values(Snapshot(conn, now), day, model, naive=naive, loaders=loaders)
    runs: list[tuple[ForecastRun, pd.DataFrame]] = []
    for found in forecasts:
        # A model that could not run may not even be installed: the numbers are a baseline's.
        config: dict[str, object] = {"kind": "baseline"}
        if found.ran:
            config = {**model_config(SPECS[found.model]), "forecast_on": on}
            if remote is not None and remote.gpu is not None:
                config["gpu"] = remote.gpu
        run = ForecastRun(
            model=found.model,
            delivery_day=day,
            issue_time=issued,
            data_cutoff=now,
            fallback=found.fallback,
            git_sha=git.sha,
            git_dirty=git.dirty,
            lock_sha256=lock,
            config=config,
        )
        runs.append((run, found.values))
    stored = replace_forecasts(conn, runs)
    for run, values in runs:
        outcome = stored[run.model]
        if isinstance(outcome, LiveForecastError):
            # That of ``model`` is raised below.
            if run.model != model:
                logger.warning("%s", outcome)
            continue
        logger.info(
            "forecast of %s with %s stored (%d quarter-hours, fallback: %s)",
            day,
            run.model,
            len(values),
            run.fallback,
            extra={"run_id": outcome, "fallback": run.fallback},
        )
    own = stored[model]
    if isinstance(own, LiveForecastError):
        raise own
    return own
