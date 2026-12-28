"""Score the stored forecasts of a delivery day against its published prices."""

import logging
from datetime import UTC, date, datetime, timedelta

import numpy as np
import pandas as pd

from epp.backtest.baselines import forecast_baselines
from epp.backtest.metrics import REFERENCE, interval_scores, scores
from epp.backtest.run import actual_prices
from epp.errors import EppError
from epp.ingest import admie
from epp.slots import intervals
from epp.store.forecasts import (
    Score,
    read_forecasts,
    upsert_scores,
)
from epp.store.observations import Connection, Snapshot

logger = logging.getLogger(__name__)


class NothingToScoreError(EppError):
    """No forecast of the day is stored."""


class PricesNotPublishedError(EppError):
    """The prices of the day are not stored for every quarter-hour."""


class NotLiveError(EppError):
    """No forecast of the day was made before its gate closure."""


class NoNaiveForecastError(EppError):
    """The EPF naive forecast of the day cannot be made, so there is no reference."""


def _score(run: pd.DataFrame, day: date, naive: pd.Series, actual: pd.Series) -> Score:
    """Return the score of the forecast ``run`` (``model``, ``ts_utc``, ``p10``, ``p50``, ``p90``).

    ``naive`` is the EPF naive forecast and ``actual`` the price, both indexed by ``ts_utc``.
    """
    model = str(run["model"].iloc[0])
    frame = pd.DataFrame(
        {
            "day": day,
            "ts_utc": run["ts_utc"],
            model: run["p50"],
            f"{model}_p10": run["p10"],
            f"{model}_p90": run["p90"],
        }
    )
    points = frame[["day", "ts_utc", model]]
    # The stored EPF naive forecast is its own reference: its stored values are the ones scored.
    if model != REFERENCE:
        points = points.assign(**{REFERENCE: frame["ts_utc"].map(naive)})
    # An exact naive forecast has no error to divide by: rmae is then None.
    with np.errstate(divide="ignore", invalid="ignore"):
        table = scores(points, actual)
    mae = table[table["scope"] == "all"].set_index("model")["mae"]
    band = interval_scores(frame, actual)
    interval = band[band["scope"] == "all"].iloc[0]
    naive_mae = float(mae[REFERENCE])
    return Score(
        mae=float(mae[model]),
        naive_mae=naive_mae,
        rmae=float(mae[model]) / naive_mae if naive_mae else None,
        pinball_loss=float(interval["pinball"]),
        coverage=float(interval["coverage"]),
    )


def missing_prices(actual: pd.Series, day: date) -> int:
    """Return how many quarter-hours of ``day`` have no price in ``actual``."""
    return len(intervals(day).difference(pd.DatetimeIndex(actual.index)))


def run_score(conn: Connection, day: date) -> None:
    """Score the live forecasts of the delivery day ``day`` and store the scores.

    Live means stored (``forecast_run.created_at``) before the gate closure of the day (13:00
    Athens on D-1), before which no price of the day can exist. A later forecast is skipped, so
    a past day, the holdout included (DEC-021), cannot be forecast and then scored. The EPF naive
    forecast is read as known at the issue time of ``day``, the prices as known now.
    """
    forecasts = read_forecasts(conn, day)
    if forecasts.empty:
        msg = f"no forecast of {day} is stored"
        raise NothingToScoreError(msg)
    snapshot = Snapshot(conn, datetime.now(UTC))
    actual = actual_prices(snapshot, day, day + timedelta(days=1))
    missing = missing_prices(actual, day)
    if missing:
        msg = f"the prices of {day} are not published yet: {missing} quarter-hours are missing"
        raise PricesNotPublishedError(msg)
    closure = admie.gate_closure(day)
    late = forecasts[forecasts["created_at"] >= closure]
    for model in late["model"].unique():
        logger.warning(
            "%s on %s is not scored: it was made after the gate closure at %s",
            model,
            day,
            closure.isoformat(),
        )
    forecasts = forecasts[forecasts["created_at"] < closure]
    if forecasts.empty:
        msg = f"no forecast of {day} was made before its gate closure: nothing to score"
        raise NotLiveError(msg)
    naive = forecast_baselines(snapshot, [day]).set_index("ts_utc")[REFERENCE]
    if naive.isna().any():
        msg = f"{day}: the EPF naive forecast needs prices that were not known at issue time"
        raise NoNaiveForecastError(msg)
    found = {
        int(str(run_id)): _score(run, day, naive, actual)
        for run_id, run in forecasts.groupby("run_id")
    }
    upsert_scores(conn, found)
    for run_id, run in forecasts.groupby("run_id"):
        score = found[int(str(run_id))]
        logger.info(
            "%s on %s: MAE %.2f, naive MAE %.2f, coverage %.1f%%",
            run["model"].iloc[0],
            day,
            score.mae,
            score.naive_mae,
            score.coverage,
        )
