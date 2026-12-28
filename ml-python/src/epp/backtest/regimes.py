"""The errors of each model per price regime: negative or zero, ordinary, and spikes.

The regimes are fixed before any result is seen. A price is a spike when it is above the 95%
quantile of the prices of the 365 days before its delivery day, so the threshold is known when the
forecast is issued. Which regime an interval falls in is still only known from its outcome.
"""

from datetime import date, timedelta

import numpy as np
import pandas as pd

from epp.backtest.metrics import interval_scores, model_names, scored_errors
from epp.timegrid import MARKET_TZ

SPIKE_QUANTILE = 0.95
HISTORY_DAYS = 365
NEGATIVE, ORDINARY, SPIKE = "negative or zero", "ordinary", "spike"


def spike_thresholds(actual: pd.Series, days: list[date]) -> dict[date, float]:
    """Return the spike threshold of each of ``days`` that has prices on all 365 days before it.

    ``actual`` is the price per ``ts_utc``, every 15 minutes.
    """
    local = pd.DatetimeIndex(actual.index).tz_convert(MARKET_TZ)
    by_day = {
        day: part.to_numpy() for day, part in actual.dropna().groupby(local.date[actual.notna()])
    }
    found = {}
    for day in days:
        before = [by_day.get(day - timedelta(days=back)) for back in range(1, HISTORY_DAYS + 1)]
        window = [prices for prices in before if prices is not None]
        if len(window) == HISTORY_DAYS:
            found[day] = float(np.quantile(np.concatenate(window), SPIKE_QUANTILE))
    return found


def price_regimes(forecasts: pd.DataFrame, actual: pd.Series) -> pd.Series:
    """Return the regime of each row of ``forecasts``, NaN for a day without a threshold."""
    days = forecasts["day"].map(lambda day: date.fromisoformat(str(day)))
    threshold = days.map(spike_thresholds(actual, sorted(set(days))))
    price = forecasts["ts_utc"].map(actual)
    regime = pd.Series(ORDINARY, index=forecasts.index, dtype=object)
    regime[price > threshold] = SPIKE
    regime[price <= 0] = NEGATIVE
    return regime.where(threshold.notna() & price.notna())


def regime_scores(forecasts: pd.DataFrame, actual: pd.Series) -> pd.DataFrame:
    """Return the scores of each model per regime, on the days that have every value.

    One row per regime and model: intervals, days, MAE, bias (mean of forecast minus actual),
    pinball loss and P10-P90 coverage (percent). A regime without an interval has no row.
    """
    scored = set(scored_errors(forecasts, actual)["day"])
    frame = forecasts[forecasts["day"].isin(scored)]
    regime = price_regimes(frame, actual)
    models = model_names(forecasts)
    rows: list[dict[str, object]] = []
    for name in (NEGATIVE, ORDINARY, SPIKE):
        part = frame[regime == name]
        if part.empty:
            continue
        errors = scored_errors(part, actual)[models]
        bands = interval_scores(part, actual)
        bands = bands[bands["scope"] == "all"].set_index("model")
        pinball, coverage = bands["pinball"].to_dict(), bands["coverage"].to_dict()
        rows.extend(
            {
                "regime": name,
                "model": model,
                "intervals": len(part),
                "days": part["day"].nunique(),
                "mae": float(errors[model].abs().mean()),
                "bias": float(errors[model].mean()),
                "pinball": pinball[model],
                "coverage": coverage[model],
            }
            for model in models
        )
    return pd.DataFrame(rows)
