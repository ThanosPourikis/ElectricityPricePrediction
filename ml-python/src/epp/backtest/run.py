"""Run the baselines over a window of delivery days and write the report and the forecasts."""

import logging
from datetime import UTC, date, datetime, timedelta
from itertools import combinations
from pathlib import Path

import pandas as pd

from epp.backtest.baselines import MODELS, expand_quarter_hours, forecast_baselines
from epp.backtest.metrics import daily_abs_errors, diebold_mariano, hourly_mae, scores
from epp.errors import EppError
from epp.ingest import henex
from epp.store.observations import Connection, read_as_of
from epp.timegrid import MARKET_TZ, day_bounds, days_between

logger = logging.getLogger(__name__)

# The days from here on stay unseen until Phase 4 picks a model (DEC-021).
HOLDOUT_START = date(2026, 7, 1)
SIGNIFICANCE = 0.05
# Smaller p-values are shown as "<0.001".
P_VALUE_FLOOR = 0.001


class HoldoutError(EppError):
    """The window reaches into the holdout."""


class NoScoredDaysError(EppError):
    """No day of the window has every forecast and its actual prices."""


def _actual_prices(conn: Connection, start: date, end: date) -> pd.Series:
    """Return the latest vintage of the price of the days ``[start, end)``, every 15 minutes."""
    first = day_bounds(start, MARKET_TZ)[0]
    last = day_bounds(end - timedelta(days=1), MARKET_TZ)[1]
    rows = read_as_of(conn, [henex.SERIES_ID], first, last, datetime.now(UTC))
    frame = pd.DataFrame(
        [(row.ts_utc, row.value, row.resolution_minutes) for row in rows],
        columns=["ts_utc", "value", "resolution_minutes"],
    )
    frame["ts_utc"] = pd.to_datetime(frame["ts_utc"], utc=True)
    return expand_quarter_hours(frame).set_index("ts_utc")["value"].astype(float)


def _table(header: list[str], rows: list[list[str]]) -> str:
    """Return a Markdown table."""
    lines = ["| " + " | ".join(header) + " |", "|" + "|".join("---" for _ in header) + "|"]
    lines.extend("| " + " | ".join(row) + " |" for row in rows)
    return "\n".join(lines)


def _reading(first: str, second: str, p_value: float, statistic: float) -> str:
    """Return one sentence that says what a Diebold-Mariano result means."""
    if p_value >= SIGNIFICANCE:
        return f"No clear difference between {first} and {second}."
    better = first if statistic < 0 else second
    return f"{better} has the lower error, and the difference is unlikely to be chance."


def _report(
    start: date, end: date, forecasts: pd.DataFrame, actual: pd.Series
) -> tuple[str, pd.DataFrame]:
    """Return the Markdown report and the overall scores."""
    table = scores(forecasts, actual)
    daily = daily_abs_errors(forecasts, actual)
    total, scored = forecasts["day"].nunique(), len(daily)
    if scored == 0:
        msg = f"no day of {start} to {end} has every forecast and its actual prices"
        raise NoScoredDaysError(msg)
    score_rows = [
        [str(r.scope), str(r.model), f"{r.mae:.2f}", f"{r.rmse:.2f}", f"{r.rmae:.3f}", str(r.days)]
        for r in table.itertuples()
    ]
    hour_rows = [
        [f"{hour:02d}", *(f"{row[model]:.2f}" for model in MODELS)]
        for hour, row in hourly_mae(forecasts, actual).iterrows()
    ]
    dm_rows: list[list[str]] = []
    for first, second in combinations(MODELS, 2):
        statistic, p_value = diebold_mariano(daily[first], daily[second])
        reading = _reading(first, second, p_value, statistic)
        p_text = "<0.001" if p_value < P_VALUE_FLOOR else f"{p_value:.3f}"
        dm_rows.append([f"{first} vs {second}", f"{statistic:.2f}", p_text, reading])
    text = "\n\n".join(
        [
            f"# Baseline backtest {start} to {end}",
            f"Delivery days from {start} up to, not including, {end}: {total} days, {scored} "
            f"scored and {total - scored} excluded. A day is excluded for every model when a "
            "forecast or an actual price is missing. Each forecast is issued at 10:00 Athens "
            "time on the day before, and only uses what was known then. Prices are in EUR/MWh.",
            "## Scores\n\nrMAE is the MAE divided by the MAE of epf_naive on the same intervals, "
            "so below 1 beats the EPF naive.",
            _table(["scope", "model", "MAE", "RMSE", "rMAE", "days"], score_rows),
            "## MAE per hour\n\nThe hour is the Brussels hour of the delivery day.",
            _table(["hour", *MODELS], hour_rows),
            "## Diebold-Mariano tests\n\nOn the daily mean absolute errors, two-sided, "
            "Newey-West variance with 7 lags, normal distribution. A negative statistic means "
            "the first model is better. A p-value below 0.05 means the difference is unlikely "
            "to be chance.",
            _table(["pair", "statistic", "p-value", "reading"], dm_rows),
        ]
    )
    return text + "\n", table


def run_backtest(conn: Connection, start: date, end: date, out_dir: Path) -> Path:
    """Score the baselines on the delivery days ``[start, end)`` and return the report path.

    Writes ``report.md`` and ``forecasts.csv`` to ``out_dir / "<start>_<end>"``.
    """
    if end > HOLDOUT_START:
        msg = (
            f"end {end} is after {HOLDOUT_START}: "
            "the holdout stays unseen until Phase 4 picks a model"
        )
        raise HoldoutError(msg)
    forecasts = forecast_baselines(conn, days_between(start, end))
    actual = _actual_prices(conn, start, end)
    text, overall = _report(start, end, forecasts, actual)
    folder = out_dir / f"{start}_{end}"
    folder.mkdir(parents=True, exist_ok=True)
    forecasts.to_csv(folder / "forecasts.csv", index=False)
    report = folder / "report.md"
    report.write_text(text, encoding="utf-8")
    for row in overall[overall["scope"] == "all"].itertuples():
        logger.info("%s: MAE %.2f, rMAE %.3f", row.model, row.mae, row.rmae)
    return report
