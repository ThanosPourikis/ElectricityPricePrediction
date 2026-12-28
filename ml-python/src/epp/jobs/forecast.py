"""Forecast one delivery day with a model that needs no fit, and store it.

The forecast comes from the code of the backtest (``compute_forecasts``), so for the same data it
is the backtest's. A missing input follows the backtest's rule. If the model itself fails (its
weights cannot be loaded, or it raises an ``EppError``), the EPF naive forecast is stored instead,
marked ``fallback``. Any other exception is a programming error and is not caught.

The two pretrained models can run on another machine (``on``). A ``RemoteForecastError`` then
propagates and nothing is stored, so the daily job can try again on this machine.
"""

import logging
from datetime import UTC, date, datetime, timedelta
from typing import Final

import numpy as np
import pandas as pd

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
from epp.store.forecasts import ForecastRun, replace_forecast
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


def forecast_values(
    snapshot: Snapshot, day: date, model: str, *, naive: bool = False, loaders: Loaders = LOCAL
) -> tuple[pd.DataFrame, bool, bool]:
    """Return the forecast of ``day``, whether it is a fallback, and whether the model ran.

    The frame has ``ts_utc``, ``p10``, ``p50`` and ``p90`` for every quarter-hour of the day.
    With ``naive`` the model is not run and the fallback is returned.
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
    if result is None:
        result = compute_forecasts(snapshot, day, end, live=True)
        name, fallback, ran = REFERENCE, True, False
    else:
        name, fallback, ran = model, day in result.runs[model].fallback_days, True
    table = result.table
    values = pd.DataFrame(
        {
            "ts_utc": table["ts_utc"],
            "p10": table[f"{name}_p10"],
            "p50": table[name],
            "p90": table[f"{name}_p90"],
        }
    )
    if values[["p10", "p50", "p90"]].isna().any(axis=None):
        msg = f"{day}: no EPF naive forecast either, a reference price or its errors are missing"
        raise NoForecastError(msg)
    if fallback:
        # The band of the EPF naive forecast is made from its past errors, which can all be on one
        # side of it. It is widened to hold the forecast. A model's own band is never changed.
        values["p10"] = np.minimum(values["p10"], values["p50"])
        values["p90"] = np.maximum(values["p90"], values["p50"])
    return values, fallback, ran


def run_forecast(
    conn: Connection,
    day: date,
    model: str,
    *,
    naive: bool = False,
    on: ForecastOn = "local",
) -> int:
    """Forecast the delivery day ``day`` with ``model`` and store it. Returns the run id.

    Only what was known at the issue time of ``day`` is read. A rerun replaces the rows of the
    same model and day. With ``naive`` the model is not run: the EPF naive forecast is stored as
    its fallback. ``on`` is where the pretrained models run.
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
    values, fallback, ran = forecast_values(
        Snapshot(conn, now), day, model, naive=naive, loaders=loaders
    )
    # A model that could not run may not even be installed: the stored numbers are a baseline's.
    config: dict[str, object] = {"kind": "baseline"}
    if ran:
        config = {**model_config(SPECS[model]), "forecast_on": on}
        if remote is not None and remote.gpu is not None:
            config["gpu"] = remote.gpu
    run = ForecastRun(
        model=model,
        delivery_day=day,
        issue_time=issued,
        data_cutoff=now,
        fallback=fallback,
        git_sha=git.sha,
        git_dirty=git.dirty,
        lock_sha256=lock,
        config=config,
    )
    run_id = replace_forecast(conn, run, values)
    logger.info(
        "forecast of %s with %s stored (%d quarter-hours, fallback: %s)",
        day,
        model,
        len(values),
        fallback,
        extra={"run_id": run_id, "fallback": fallback},
    )
    return run_id
