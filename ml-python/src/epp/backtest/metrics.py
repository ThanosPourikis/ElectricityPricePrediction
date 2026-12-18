"""Scores of the forecasts: errors per scope, the bands, and the Diebold-Mariano test."""

from math import copysign, inf, sqrt
from statistics import NormalDist

import numpy as np
import numpy.typing as npt
import pandas as pd

from epp.backtest.bands import HIGH, LOW
from epp.timegrid import MARKET_TZ

MTU_START = pd.Timestamp("2025-10-01")
# The first day after the publication of the weights of Chronos-2 (2025-10-30, the later of the
# two pretrained models) and the days after it, which the pretrained models cannot have seen.
UNSEEN_START = pd.Timestamp("2025-11-01")
DM_LAGS = 7
REFERENCE = "epf_naive"
_BAND_SUFFIXES = ("_p10", "_p90")


def model_names(forecasts: pd.DataFrame) -> list[str]:
    """Return the models of a forecasts frame: every column but the keys and the bands."""
    return [
        column
        for column in forecasts.columns
        if column not in ("day", "ts_utc") and not column.endswith(_BAND_SUFFIXES)
    ]


def _scored_frame(forecasts: pd.DataFrame, actual: pd.Series) -> pd.DataFrame:
    """Return the forecasts with ``actual`` for the days that have every value, bands included."""
    frame = forecasts.join(actual.rename("actual"), on="ts_utc")
    incomplete = frame.loc[frame.drop(columns=["day", "ts_utc"]).isna().any(axis=1), "day"].unique()
    return frame[~frame["day"].isin(incomplete)]


def scored_errors(forecasts: pd.DataFrame, actual: pd.Series) -> pd.DataFrame:
    """Return forecast minus actual per interval, for the days with every value present.

    ``actual`` is indexed by ``ts_utc``. A day with a NaN forecast or a missing actual price is
    dropped for every model, so all models are scored on the same days.
    """
    frame = _scored_frame(forecasts, actual)
    errors = frame[["day", "ts_utc"]].copy()
    for model in model_names(forecasts):
        errors[model] = frame[model] - frame["actual"]
    return errors.reset_index(drop=True)


def daily_abs_errors(forecasts: pd.DataFrame, actual: pd.Series) -> pd.DataFrame:
    """Return the mean absolute error of each model per scored day (rows are days)."""
    errors = scored_errors(forecasts, actual)
    return errors[model_names(forecasts)].abs().groupby(errors["day"]).mean()


def scores(forecasts: pd.DataFrame, actual: pd.Series) -> pd.DataFrame:
    """Return MAE, RMSE, rMAE and the number of days per scope and model.

    Scopes: all days, each calendar year, before and from 2025-10-01, and from 2025-11-01 (after
    the weights of the pretrained models were published). rMAE is the MAE divided by the MAE of the
    EPF naive forecast on the same intervals.
    """
    errors = scored_errors(forecasts, actual)
    models = model_names(forecasts)
    days = pd.to_datetime(errors["day"])
    masks = {"all": days.notna()}
    masks.update({str(year): days.dt.year == year for year in sorted(set(days.dt.year))})
    masks["before 2025-10-01"] = days < MTU_START
    masks["from 2025-10-01"] = days >= MTU_START
    masks["from 2025-11-01"] = days >= UNSEEN_START
    rows: list[dict[str, object]] = []
    for scope, mask in masks.items():
        part = errors[mask][models]
        if part.empty:
            continue
        mae = part.abs().mean()
        rmse = (part**2).mean() ** 0.5
        rows.extend(
            {
                "scope": scope,
                "model": model,
                "mae": mae[model],
                "rmse": rmse[model],
                "rmae": mae[model] / mae[REFERENCE],
                "days": errors.loc[mask, "day"].nunique(),
            }
            for model in models
        )
    return pd.DataFrame(rows)


def hourly_mae(forecasts: pd.DataFrame, actual: pd.Series) -> pd.DataFrame:
    """Return the MAE of each model (columns) per Brussels hour of the day (rows)."""
    errors = scored_errors(forecasts, actual)
    hour = errors["ts_utc"].dt.tz_convert(MARKET_TZ).dt.hour.rename("hour")
    return errors[model_names(forecasts)].abs().groupby(hour).mean()


def interval_scores(forecasts: pd.DataFrame, actual: pd.Series) -> pd.DataFrame:
    """Return the pinball loss and the P10-P90 coverage (percent) per scope and model.

    The pinball loss is the mean of the losses of P10 (quantile 0.1) and P90 (quantile 0.9). The
    scopes are all days, the days from 2025-10-01 and the days from 2025-11-01, on the days every
    model is scored on.
    """
    frame = _scored_frame(forecasts, actual)
    days = pd.to_datetime(frame["day"])
    masks = {
        "all": days.notna(),
        "from 2025-10-01": days >= MTU_START,
        "from 2025-11-01": days >= UNSEEN_START,
    }
    rows: list[dict[str, object]] = []
    for scope, mask in masks.items():
        part = frame[mask]
        if part.empty:
            continue
        for model in model_names(forecasts):
            low, high = part[f"{model}_p10"], part[f"{model}_p90"]
            loss_low = np.maximum(LOW * (part["actual"] - low), (LOW - 1) * (part["actual"] - low))
            loss_high = np.maximum(
                HIGH * (part["actual"] - high), (HIGH - 1) * (part["actual"] - high)
            )
            rows.append(
                {
                    "scope": scope,
                    "model": model,
                    "pinball": float(((loss_low + loss_high) / 2).mean()),
                    "coverage": float(((part["actual"] >= low) & (part["actual"] <= high)).mean())
                    * 100,
                }
            )
    return pd.DataFrame(rows)


def diebold_mariano(loss_a: npt.ArrayLike, loss_b: npt.ArrayLike) -> tuple[float, float]:
    """Return the Diebold-Mariano statistic and its two-sided p-value for two loss series.

    The long-run variance of the loss difference is Newey-West with Bartlett weights and 7 lags,
    and the statistic is compared with the normal distribution. Negative means A is better.
    """
    diff = np.asarray(loss_a, dtype=np.float64) - np.asarray(loss_b, dtype=np.float64)
    count = len(diff)
    mean = float(diff.mean())
    centered = diff - mean
    variance = float(centered @ centered) / count
    for lag in range(1, min(DM_LAGS, count - 1) + 1):
        weight = 1 - lag / (DM_LAGS + 1)
        variance += 2 * weight * float(centered[lag:] @ centered[:-lag]) / count
    if variance <= 0:
        return (0.0, 1.0) if mean == 0 else (copysign(inf, mean), 0.0)
    statistic = mean / sqrt(variance / count)
    return statistic, 2 * NormalDist().cdf(-abs(statistic))
