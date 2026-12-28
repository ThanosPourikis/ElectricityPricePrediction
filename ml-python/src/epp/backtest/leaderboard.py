"""Merge the forecasts of recorded backtest runs and rank their models in one report."""

import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pandas as pd

from epp.backtest.metrics import (
    MTU_START,
    REFERENCE,
    UNSEEN_START,
    daily_abs_errors,
    diebold_mariano,
    interval_scores,
    model_names,
    scores,
)
from epp.backtest.regimes import (
    HISTORY_DAYS,
    NEGATIVE,
    ORDINARY,
    SPIKE,
    SPIKE_QUANTILE,
    regime_scores,
)
from epp.backtest.run import (
    HOLDOUT_START,
    P_VALUE_FLOOR,
    SIGNIFICANCE,
    HoldoutError,
    NoScoredDaysError,
    actual_prices,
    markdown_table,
)
from epp.errors import EppError
from epp.slots import intervals
from epp.store.observations import Connection, Snapshot
from epp.timegrid import MARKET_TZ, day_bounds

logger = logging.getLogger(__name__)

BENCHMARK = "lear"
# Forecasts of one model in two runs may differ by rounding (GPU libraries), in EUR/MWh.
TOLERANCE = 0.01
# The first line of a report: the run id and the data cut-off (see ``run._header``).
RUN_LINE = re.compile(r"Run (\d+), git .+, data cut-off (\S+), data \w+")
# Each scope with its first day (None: every day) and its title.
SCOPES: tuple[tuple[str, pd.Timestamp | None, str], ...] = (
    ("all", None, "All common days"),
    ("from 2025-10-01", MTU_START, "From 2025-10-01 (15 minute prices)"),
    ("from 2025-11-01", UNSEEN_START, "From 2025-11-01 (unseen by the pretrained weights)"),
)


class LeaderboardError(EppError):
    """The recorded runs cannot be read or do not fit together."""


@dataclass(frozen=True)
class RecordedRun:
    """The folder of one ``epp backtest`` run: its first report line and its forecasts."""

    folder: Path
    header: str
    cutoff: datetime
    forecasts: pd.DataFrame


def load_run(folder: Path) -> RecordedRun:
    """Read ``report.md`` and ``forecasts.csv`` of a run folder. Refuses the holdout."""
    try:
        with (folder / "report.md").open(encoding="utf-8") as report:
            header = report.readline().strip()
        forecasts = pd.read_csv(folder / "forecasts.csv")
    except (OSError, ValueError) as exc:
        msg = f"cannot read the run in {folder}: {exc}"
        raise LeaderboardError(msg) from exc
    match = RUN_LINE.fullmatch(header)
    if match is None:
        msg = f"the first line of {folder / 'report.md'} does not name a run: {header!r}"
        raise LeaderboardError(msg)
    if not {"day", "ts_utc"} <= set(forecasts.columns):
        msg = f"{folder / 'forecasts.csv'} has no day or ts_utc column"
        raise LeaderboardError(msg)
    forecasts["ts_utc"] = pd.to_datetime(forecasts["ts_utc"], utc=True)
    _refuse_holdout(folder, forecasts)
    _check_days(folder, forecasts)
    bands = [f"{m}_{q}" for m in model_names(forecasts) for q in ("p10", "p90")]
    missing = [column for column in bands if column not in forecasts.columns]
    if missing:
        msg = f"{folder / 'forecasts.csv'} has no column {', '.join(missing)}"
        raise LeaderboardError(msg)
    return RecordedRun(folder, header, datetime.fromisoformat(match[2]), forecasts)


def _refuse_holdout(folder: Path, forecasts: pd.DataFrame) -> None:
    """Raise if a day or a timestamp of ``forecasts`` is in the holdout."""
    first = day_bounds(HOLDOUT_START, MARKET_TZ)[0]
    days = pd.to_datetime(forecasts["day"])
    if (days >= pd.Timestamp(HOLDOUT_START)).any() or (forecasts["ts_utc"] >= first).any():
        msg = (
            f"{folder} has forecasts from {HOLDOUT_START} on: "
            "the holdout stays unseen until Phase 4 picks a model"
        )
        raise HoldoutError(msg)


def _check_days(folder: Path, forecasts: pd.DataFrame) -> None:
    """Raise unless every day has each of its quarter-hours (92, 96 or 100) exactly once."""
    for day, stamps in forecasts.groupby("day")["ts_utc"]:
        wanted = intervals(date.fromisoformat(str(day)))
        if not pd.DatetimeIndex(stamps).sort_values().equals(wanted):
            msg = (
                f"{folder / 'forecasts.csv'}: day {day} does not have its {len(wanted)} "
                "quarter-hours, each once"
            )
            raise LeaderboardError(msg)


def _check_agreement(first: RecordedRun, second: RecordedRun) -> None:
    """Raise if a model that is in both runs does not have the same forecasts in them.

    A forecast or band that only one of the two has is a difference too.
    """
    a, b = first.forecasts.set_index("ts_utc"), second.forecasts.set_index("ts_utc")
    shared = a.index.intersection(b.index)
    for model in sorted(set(model_names(first.forecasts)) & set(model_names(second.forecasts))):
        columns = [model, f"{model}_p10", f"{model}_p90"]
        left, right = a.loc[shared, columns], b.loc[shared, columns]
        lone = left.isna() != right.isna()
        if lone.any().any():
            lacks_first = bool((left.isna() & lone).any().any())
            holder, other = (second, first) if lacks_first else (first, second)
            msg = (
                f"{model} has a forecast in {holder.folder} and none in {other.folder} "
                f"for {int(lone.any(axis=1).sum())} intervals"
            )
            raise LeaderboardError(msg)
        gap = (left - right).abs()
        if (gap > TOLERANCE).any().any():
            msg = (
                f"{model} differs between {first.folder} and {second.folder} "
                f"(largest difference {gap.max().max():.4f} EUR/MWh, allowed {TOLERANCE})"
            )
            raise LeaderboardError(msg)


def run_exclusions(runs: Sequence[RecordedRun]) -> dict[str, set[str]]:
    """Return the days that are not scored by every run, per reason.

    The days are those from the first to the last day of any run. A day can have several reasons.
    """
    present = [set(run.forecasts["day"]) for run in runs]
    every = set().union(*present)
    calendar = {str(day.date()) for day in pd.date_range(min(every), max(every))}
    found: dict[str, set[str]] = {"in no run": calendar - every}
    for run, days in zip(runs, present, strict=True):
        frame = run.forecasts
        found[f"missing in run `{run.folder.name}`"] = every - days
        for model in model_names(frame):
            empty = frame[[model, f"{model}_p10", f"{model}_p90"]].isna().any(axis=1)
            reason = f"no forecast of {model} in run `{run.folder.name}`"
            found[reason] = set(frame.loc[empty, "day"])
    return {reason: days for reason, days in found.items() if days}


def _warn_excluded(reasons: dict[str, set[str]]) -> None:
    for reason, days in reasons.items():
        logger.warning(
            "%d days excluded (%s), from %s to %s", len(days), reason, min(days), max(days)
        )


def merge_runs(runs: Sequence[RecordedRun]) -> pd.DataFrame:
    """Return one forecasts frame with every model, on the days every run scored.

    A run scored a day when all its forecasts and bands of the day are there. A model in two runs
    is kept once, from the first one.
    """
    if len({run.cutoff for run in runs}) > 1:
        msg = "the runs have different data cut-offs: " + ", ".join(
            f"{run.folder} {run.cutoff.isoformat()}" for run in runs
        )
        raise LeaderboardError(msg)
    for position, first in enumerate(runs):
        for second in runs[position + 1 :]:
            _check_agreement(first, second)
    reasons = run_exclusions(runs)
    _warn_excluded(reasons)
    days = set().union(*(set(run.forecasts["day"]) for run in runs))
    days -= set().union(*reasons.values())
    if not days:
        msg = "no day is scored by every run"
        raise NoScoredDaysError(msg)
    # Every day that is left has all its quarter-hours in every run (see ``load_run``).
    merged, *others = [
        run.forecasts[run.forecasts["day"].isin(days)].set_index("ts_utc").sort_index()
        for run in runs
    ]
    for part in others:
        new = [column for column in part.columns if column not in merged.columns]
        merged = merged.join(part[new])
    return merged.reset_index()


def _excluded_text(runs: Sequence[RecordedRun], scored: pd.Index) -> str:
    """Return the sentence, and the reasons, on the days of the runs that are not scored."""
    reasons = run_exclusions(runs)
    every = set().union(*(set(run.forecasts["day"]) for run in runs))
    every |= reasons.get("in no run", set())
    priceless = every - set(scored) - set().union(*reasons.values())
    if priceless:
        reasons["missing price"] = priceless
        _warn_excluded({"missing price": priceless})
    if not reasons:
        return f"The runs have {len(every)} days and none is excluded."
    lines = [
        f"- {len(days)} days, {min(days)} to {max(days)}: {reason}."
        for reason, days in reasons.items()
    ]
    return (
        f"The runs have {len(every)} days and {len(every) - len(scored)} are excluded. A day can "
        "have more than one reason:\n\n" + "\n".join(lines)
    )


def _p_text(p_value: float) -> str:
    return "<0.001" if p_value < P_VALUE_FLOOR else f"{p_value:.3f}"


def score_table(forecasts: pd.DataFrame, actual: pd.Series) -> pd.DataFrame:
    """Return the scores of every model on all days of ``forecasts``, the lowest MAE first.

    Indexed by model, with the columns of ``scores`` and ``pinball`` and ``coverage`` of the band.
    """
    overall = scores(forecasts, actual)
    overall = overall[overall["scope"] == "all"].set_index("model")
    bands = interval_scores(forecasts, actual)
    bands = bands[bands["scope"] == "all"].set_index("model")
    return overall.join(bands[["pinball", "coverage"]]).sort_values("mae", kind="stable")


def recorded_actuals(
    conn: Connection,
    runs: Sequence[RecordedRun],
    forecasts: pd.DataFrame,
    *,
    days_before: int = 0,
) -> pd.Series:
    """Return the actual prices of the days of ``forecasts`` at the cut-off of ``runs``.

    ``days_before`` also reads that many days before the first one.
    """
    days = [date.fromisoformat(day) for day in forecasts["day"].unique()]
    snapshot = Snapshot(conn, runs[0].cutoff)
    first = min(days) - timedelta(days=days_before)
    return actual_prices(snapshot, first, max(days) + timedelta(days=1))


def _scope_section(forecasts: pd.DataFrame, actual: pd.Series, scope: str) -> list[str]:
    """Return the scores, the tests and the statements of the days of ``forecasts``."""
    daily = daily_abs_errors(forecasts, actual)
    table = score_table(forecasts, actual)
    ranked = [str(model) for model in table.index]
    best = ranked[0]
    score_rows = [
        [
            str(r.Index),
            f"{r.mae:.2f}",
            f"{r.rmae:.3f}",
            f"{r.pinball:.2f}",
            f"{r.coverage:.1f}",
            str(r.days),
        ]
        for r in table.itertuples()
    ]

    def cell(first: str, second: str) -> str:
        if first == second:
            return ""
        statistic, p_value = diebold_mariano(daily[first], daily[second])
        return f"{statistic:.2f} ({_p_text(p_value)})"

    def clearly_lower(first: str, second: str) -> bool:
        statistic, p_value = diebold_mariano(daily[first], daily[second])
        return statistic < 0 and p_value < SIGNIFICANCE

    statements = []
    for reference in (BENCHMARK, REFERENCE):
        others = [model for model in ranked if model != reference]
        beat = [model for model in others if clearly_lower(model, reference)]
        rest = [model for model in others if model not in beat]
        statements.append(
            f"- Beat {reference}: {', '.join(beat) or 'none'}. "
            f"Do not beat {reference}: {', '.join(rest) or 'none'}."
        )
    unclear = [model for model in ranked[1:] if not clearly_lower(best, model)]
    statements.append(
        f"- Lowest MAE: {best}. Not clearly better than: {', '.join(unclear) or 'no other model'}."
    )
    test_rows = [
        [model, cell(model, BENCHMARK), cell(model, REFERENCE), cell(best, model)]
        for model in ranked
    ]
    return [
        markdown_table(["model", "MAE", "rMAE", "pinball loss", "coverage %", "days"], score_rows),
        f"Diebold-Mariano tests, {scope}: statistic and, in brackets, p-value. A negative "
        "statistic means the model named first in the column header has the lower error.",
        markdown_table(
            [
                "model",
                f"model vs {BENCHMARK}",
                f"model vs {REFERENCE}",
                f"{best} vs model",
            ],
            test_rows,
        ),
        "\n".join(statements),
    ]


def _regime_sections(forecasts: pd.DataFrame, actual: pd.Series) -> list[str]:
    """Return the section on the errors per price regime, for all common days."""
    table = regime_scores(forecasts, actual)
    if table.empty:
        return []
    titles = {
        NEGATIVE: "Negative or zero prices (price <= 0)",
        ORDINARY: "Ordinary prices (above 0, not a spike)",
        SPIKE: "Spikes (above the threshold of the day)",
    }
    days = daily_abs_errors(forecasts, actual).index
    without = len(days) - int(table.drop_duplicates("regime")["days"].max())
    sections: list[str] = [
        "## Price regimes",
        "All common days, each interval in one regime. A spike is a price above the "
        f"{SPIKE_QUANTILE:.0%} quantile of the prices of the {HISTORY_DAYS} days before its "
        "delivery day, so the threshold is known when the forecast is issued. Bias is the mean of "
        "forecast minus actual. The regime of an interval is only known from its price, and "
        "choosing intervals by the outcome makes the errors in the tails look large for every "
        "honest forecast (the forecaster's dilemma, Lerch et al., Statistical Science 32(1), "
        "2017). Use these tables to see where the models differ, not to select a model.",
    ]
    if without > 0 and table["days"].max() < len(days):
        sections.append(f"Days without {HISTORY_DAYS} days of prices before them are in no regime.")
    for name, title in titles.items():
        part = table[table["regime"] == name].sort_values("mae", kind="stable")
        if part.empty:
            sections.append(f"### {title}\n\nNo interval.")
            continue
        rows = [
            [
                str(r.model),
                f"{r.mae:.2f}",
                f"{r.bias:.2f}",
                f"{r.pinball:.2f}",
                f"{r.coverage:.1f}",
            ]
            for r in part.itertuples()
        ]
        first = part.iloc[0]
        sections += [
            f"### {title}",
            f"{first['intervals']} intervals on {first['days']} days.",
            markdown_table(["model", "MAE", "bias", "pinball loss", "coverage %"], rows),
        ]
    return sections


def build_leaderboard(
    runs: Sequence[RecordedRun], forecasts: pd.DataFrame, actual: pd.Series
) -> str:
    """Return the Markdown leaderboard of the merged ``forecasts`` against the ``actual`` prices."""
    models = model_names(forecasts)
    absent = [model for model in (BENCHMARK, REFERENCE) if model not in models]
    if absent:
        msg = f"the runs have no forecasts of {', '.join(absent)} to test against"
        raise LeaderboardError(msg)
    scored = daily_abs_errors(forecasts, actual).index
    if scored.empty:
        msg = "no common day has its actual prices"
        raise NoScoredDaysError(msg)
    run_lines = [
        f"- `{run.folder.name}`: {run.header}. Models: {', '.join(model_names(run.forecasts))}."
        for run in runs
    ]
    sections = [
        "# Leaderboard",
        f"{len(models)} models on the {len(scored)} delivery days from {scored.min()} to "
        f"{scored.max()} that every run scored. Actual prices are read at the data cut-off of the "
        f"runs, {runs[0].cutoff.isoformat()}. Prices are in EUR/MWh. "
        + _excluded_text(runs, scored),
        "\n".join(run_lines),
        "rMAE is the MAE divided by the MAE of epf_naive, so below 1 beats the EPF naive. The "
        "pinball loss is the mean of the P10 and P90 losses, and coverage is the share of prices "
        "inside P10 to P90 (80% if the band is right). The Diebold-Mariano tests are on the daily "
        "mean absolute errors, two-sided, Newey-West variance with 7 lags, normal distribution. A "
        f"model beats another when its MAE is lower with a p-value below {SIGNIFICANCE}. The "
        "p-values are not adjusted for the number of tests, so a p-value close to "
        f"{SIGNIFICANCE} is weak evidence. The best model is chosen on the same days it is tested "
        "on, so the tests of the best against each other one are somewhat optimistic.",
    ]
    days = pd.to_datetime(forecasts["day"])
    done: dict[int, str] = {}
    for scope, start, title in SCOPES:
        part = forecasts if start is None else forecasts[days >= start]
        sections.append(f"## {title}")
        count = len(scored) if start is None else int((pd.to_datetime(scored) >= start).sum())
        # Every scope ends on the last day, so the same count means the same days.
        if count == 0:
            sections.append("No common day in this scope.")
        elif count in done:
            sections.append(f'The same days as "{done[count]}" above.')
        else:
            done[count] = title
            sections.extend(_scope_section(part, actual, scope))
    sections.extend(_regime_sections(forecasts, actual))
    return "\n\n".join(sections) + "\n"


def write_leaderboard(conn: Connection, folders: Sequence[Path], out_dir: Path) -> Path:
    """Write ``leaderboard.md`` for the runs in ``folders`` and return its path.

    The runs are checked before anything is read from the database. The file goes to
    ``out_dir / "<UTC time>"``, so it never replaces an earlier one.
    """
    runs = [load_run(folder) for folder in folders]
    forecasts = merge_runs(runs)
    # The year before the first day is read as well, for the spike thresholds.
    actual = recorded_actuals(conn, runs, forecasts, days_before=HISTORY_DAYS)
    text = build_leaderboard(runs, forecasts, actual)
    folder = out_dir / f"{datetime.now(UTC):%Y%m%dT%H%M%SZ}"
    folder.mkdir(parents=True)
    path = folder / "leaderboard.md"
    path.write_text(text, encoding="utf-8")
    return path
