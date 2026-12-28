"""Run the baselines and the learned and pretrained models over a window, and write the report."""

import logging
import time
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from statistics import median

import numpy as np
import pandas as pd

from epp.backtest.bands import BAND_DAYS, add_bands
from epp.backtest.baselines import MODELS, forecast_baselines
from epp.backtest.metrics import (
    REFERENCE,
    UNSEEN_START,
    daily_abs_errors,
    diebold_mariano,
    hourly_mae,
    interval_scores,
    model_names,
    scores,
)
from epp.backtest.provenance import (
    SHORT_HASH,
    GitState,
    data_sha256,
    git_state,
    lock_sha256,
    model_config,
    peak_memory_mb,
)
from epp.backtest.walk_forward import (
    BLOCK_DAYS,
    LOCAL,
    Loaders,
    WalkForwardResult,
    average,
    walk_forward,
)
from epp.errors import EppError
from epp.features import GROUPS, build_features, training_targets
from epp.features_lear import COLUMNS as LEAR_COLUMNS
from epp.features_lear import build_lear_inputs
from epp.ingest import henex
from epp.models import SPECS, Spec, chronos, ddnn, tabpfn
from epp.models.average import AverageSpec
from epp.models.chronos import ChronosSpec
from epp.models.ddnn import MAX_EPOCHS, DdnnSpec
from epp.models.lear import LearSpec
from epp.models.ridge import RidgeSpec
from epp.models.tabpfn import TabpfnSpec
from epp.models.trees import MAX_TREES, TreeSpec
from epp.slots import expand_quarter_hours
from epp.store.observations import Connection, Snapshot, read_as_of
from epp.store.runs import RunRecord, insert_run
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


def actual_prices(snapshot: Snapshot, start: date, end: date) -> pd.Series:
    """Return the latest vintage of the price of the days ``[start, end)``, every 15 minutes.

    The latest vintage is the one known at the cut-off of ``snapshot``, so a rerun with the same
    cut-off reads the same prices.
    """
    first = day_bounds(start, MARKET_TZ)[0]
    last = day_bounds(end - timedelta(days=1), MARKET_TZ)[1]
    rows = read_as_of(snapshot, [henex.SERIES_ID], first, last, snapshot.cutoff)
    frame = pd.DataFrame(
        [(row.ts_utc, row.value, row.resolution_minutes) for row in rows],
        columns=["ts_utc", "value", "resolution_minutes"],
    )
    frame["ts_utc"] = pd.to_datetime(frame["ts_utc"], utc=True)
    return expand_quarter_hours(frame).set_index("ts_utc")["value"].astype(float)


def markdown_table(header: list[str], rows: list[list[str]]) -> str:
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


def _pairs(models: list[str], learned: list[str]) -> list[tuple[str, str]]:
    """Return the pairs to test: each model against epf_naive, each other learner against ridge, and
    each model that is neither Ridge nor LEAR against lear, and each average against its members."""
    pairs = [(model, REFERENCE) for model in models if model != REFERENCE]
    if "ridge" in learned:
        pairs += [(model, "ridge") for model in learned if model != "ridge"]
    if "lear" in learned:
        pairs += [
            (model, "lear")
            for model in learned
            if not isinstance(SPECS[model], RidgeSpec | LearSpec)
        ]
    for model in learned:
        spec = SPECS[model]
        if isinstance(spec, AverageSpec):
            pairs += [(model, member) for member in spec.members]
    return pairs


def _pretrained(models: list[str]) -> str:
    """Return the report section on the pretrained ``models``: the weights and what they saw."""
    unseen = f"{UNSEEN_START:%Y-%m-%d}"
    parts: list[str] = []
    named = [model for model in models if isinstance(SPECS[model], ChronosSpec)]
    if named:
        config = chronos.settings()
        parts.append(
            f"{', '.join(named)} {'is' if len(named) == 1 else 'are'} not trained here. It uses "
            f"the weights {config['model']} at commit {config['revision']} "
            f"({config['licence']}), with {config['package']} {config['package_version']}, "
            f"{config['dtype']}, on {config['device']}. Its context is the "
            f"{config['context_length']} quarter-hours ({chronos.CONTEXT_DAYS} days) before each "
            f"day. The weights were published on {config['weights_published']}."
        )
    named = [model for model in models if isinstance(SPECS[model], TabpfnSpec)]
    if named:
        config = tabpfn.settings()
        parts.append(
            f"{', '.join(named)} {'is' if len(named) == 1 else 'are'} not trained here. It uses "
            f"the weights {config['model']} (TabPFN version 2) at commit {config['revision']}, "
            f"file {config['file']} with sha256 {config['sha256']} ({config['licence']}), "
            f"with {config['package']} {config['package_version']}, on {config['device']}, "
            f"seed {config['seed']}. Its context is one quarter-hour per hour of the "
            f"{config['context_days']} days before each day, at most {config['max_rows']} rows, "
            "read again for each day, so it sees the newest prices every day while the trained "
            f"models are refitted every {BLOCK_DAYS} days. The weights were published on "
            f"{config['weights_published']} and the model card does not state the data they were "
            "trained on."
        )
    return (
        f"## Pretrained models\n\n{' '.join(parts)} The weights may have seen the prices before "
        f"they were published, so only the days from {unseen} on are certain to be unseen by "
        f'them: read the scope "from {unseen}" of the scores.'
    )


def _averages(averages: dict[str, AverageSpec]) -> str:
    """Return the report section on the ``averages``: what they average, their band and fallback."""
    parts = [
        f"{model} is the mean of {' and '.join(spec.members)}" for model, spec in averages.items()
    ]
    return (
        f"## Averages\n\n{'; '.join(parts)}, with equal weights, nothing fitted. The band of an "
        "average is the mean of the 10% and 90% quantiles of its members. On a day when a member "
        "fell back to the EPF naive forecast, the members that did not are used, and the EPF naive "
        "forecast when none is left."
    )


def _model_tables(start: date, runs: dict[str, WalkForwardResult]) -> list[str]:
    """Return the report sections on fallback days, penalties, LEAR inputs, trees, epochs, days.

    Days and blocks before ``start`` are the warm-up of the bands and are not counted.
    """
    if not runs:
        return []
    fallback_rows = [
        [model, str(sum(day >= start for day in run.fallback_days))] for model, run in runs.items()
    ]
    penalty_rows: list[list[str]] = []
    for model, run in runs.items():
        counts = Counter(penalty for block, penalty in run.penalties if block >= start)
        penalty_rows.extend(
            [model, f"{penalty:g}", str(counts[penalty])] for penalty in sorted(counts)
        )
    trained = {
        model: [days for block, days in run.training_days if block >= start]
        for model, run in runs.items()
    }
    training_rows = [
        [model, str(min(counts)), f"{median(counts):g}"]
        for model, counts in trained.items()
        if counts
    ]
    kept_rows = [
        [model, f"{np.mean([kept for block, kept in run.kept_inputs if block >= start]):.1f}"]
        for model, run in runs.items()
        if any(block >= start for block, _ in run.kept_inputs)
    ]
    tree_rows = []
    for model, run in runs.items():
        counts_by_block = [count for block, count in run.trees if block >= start]
        if counts_by_block:
            tree_rows.append(
                [
                    model,
                    str(min(counts_by_block)),
                    f"{median(counts_by_block):g}",
                    str(max(counts_by_block)),
                ]
            )
    epoch_rows = []
    for model, run in runs.items():
        epochs_by_block = [count for block, count in run.epochs if block >= start]
        if epochs_by_block:
            epoch_rows.append(
                [
                    model,
                    f"{min(epochs_by_block):.1f}",
                    f"{median(epochs_by_block):.1f}",
                    f"{max(epochs_by_block):.1f}",
                ]
            )
    tables = [
        "## Fallback days\n\nDays on which a feature of the model was missing, so its forecast is "
        "the EPF naive forecast.",
        markdown_table(["model", "days"], fallback_rows),
    ]
    if penalty_rows:
        tables += [
            "## Penalties\n\nThe Ridge penalty chosen before each block of 7 days, and how often.",
            markdown_table(["model", "penalty", "blocks"], penalty_rows),
        ]
    if kept_rows:
        tables += [
            f"## Inputs kept\n\nThe mean number of inputs (of {len(LEAR_COLUMNS)}) with a non-zero "
            "weight in a LEAR slot model, over the blocks of 7 days.",
            markdown_table(["model", "inputs kept"], kept_rows),
        ]
    if tree_rows:
        tables += [
            "## Trees\n\nThe number of trees chosen before each block of 7 days that is scored, "
            f"by early stopping (at most {MAX_TREES}): the minimum, the median and the maximum "
            f"over the blocks. A maximum of {MAX_TREES} means the search hit its upper limit.",
            markdown_table(["model", "minimum", "median", "maximum"], tree_rows),
        ]
    if epoch_rows:
        tables += [
            "## Epochs\n\nThe number of epochs of the weights a DDNN kept (the best epoch of each "
            "member, averaged over its members), per block of 7 days that is scored: the minimum, "
            f"the median and the maximum over the blocks. A maximum near {MAX_EPOCHS} means the "
            "training hit its upper limit.",
            markdown_table(["model", "minimum", "median", "maximum"], epoch_rows),
        ]
    if training_rows:
        tables += [
            "## Training days\n\nThe number of complete training days before each block of 7 days "
            "that is scored: the minimum and the median over the blocks. A comparison between two "
            "variants is only fair when these are close.",
            markdown_table(["model", "minimum", "median"], training_rows),
        ]
    return tables


def _report(
    start: date,
    end: date,
    forecasts: pd.DataFrame,
    actual: pd.Series,
    runs: dict[str, WalkForwardResult],
) -> tuple[str, pd.DataFrame, pd.DataFrame]:
    """Return the Markdown report, the overall scores and the interval scores."""
    models = model_names(forecasts)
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
        [f"{hour:02d}", *(f"{mae:.2f}" for mae in maes)]
        for hour, *maes in hourly_mae(forecasts, actual)[models].itertuples(name=None)
    ]
    intervals = interval_scores(forecasts, actual)
    own = [model for model, run in runs.items() if f"{model}_p10" in run.forecasts.columns]
    own_text = (
        f" {', '.join(own)} {'has' if len(own) == 1 else 'have'} its own band: the 10%, 50% and "
        "90% quantiles of its forecast distribution, and the band of the EPF naive forecast on a "
        "day that fell back."
        if own
        else ""
    )
    band_rows = [
        [str(r.scope), str(r.model), f"{r.pinball:.2f}", f"{r.coverage:.1f}"]
        for r in intervals.itertuples()
    ]
    pretrained = [model for model in runs if isinstance(SPECS[model], ChronosSpec | TabpfnSpec)]
    averaged = {model: spec for model in runs if isinstance(spec := SPECS[model], AverageSpec)}
    dm_rows: list[list[str]] = []
    for first, second in _pairs(models, list(runs)):
        statistic, p_value = diebold_mariano(daily[first], daily[second])
        reading = _reading(first, second, p_value, statistic)
        p_text = "<0.001" if p_value < P_VALUE_FLOOR else f"{p_value:.3f}"
        dm_rows.append([f"{first} vs {second}", f"{statistic:.2f}", p_text, reading])
    text = "\n\n".join(
        [
            f"# Backtest {start} to {end}",
            f"Delivery days from {start} up to, not including, {end}: {total} days, {scored} "
            f"scored and {total - scored} excluded. A day is excluded for every model when a "
            "forecast, a band or an actual price is missing. Each forecast is issued at 10:00 "
            "Athens time on the day before, and only uses what was known then. Prices are in "
            "EUR/MWh.",
            "## Scores\n\nrMAE is the MAE divided by the MAE of epf_naive on the same intervals, "
            "so below 1 beats the EPF naive.",
            markdown_table(["scope", "model", "MAE", "RMSE", "rMAE", "days"], score_rows),
            "## MAE per hour\n\nThe hour is the Brussels hour of the delivery day.",
            markdown_table(["hour", *models], hour_rows),
            "## Prediction intervals\n\nThe band of a day is the forecast plus the 10% and 90% "
            "quantiles of the model's own errors (actual minus forecast) in the 56 days before it, "
            "per Brussels hour. The pinball loss is the mean of the P10 and P90 losses. Coverage "
            "is the share of prices inside P10 to P90, 80% if the band is right." + own_text,
            markdown_table(["scope", "model", "pinball loss", "coverage %"], band_rows),
            *([_pretrained(pretrained)] if pretrained else []),
            *([_averages(averaged)] if averaged else []),
            *_model_tables(start, runs),
            "## Diebold-Mariano tests\n\nOn the daily mean absolute errors, two-sided, "
            "Newey-West variance with 7 lags, normal distribution. Each model is tested against "
            "epf_naive, each other learned model against ridge, and each one that is neither Ridge "
            "nor LEAR against lear, when those are in the run, and each average against its "
            "members. A negative statistic means the first model is better. A p-value below 0.05 "
            "means the difference is unlikely to be chance.",
            markdown_table(["pair", "statistic", "p-value", "reading"], dm_rows),
        ]
    )
    return text + "\n", table, intervals


@dataclass(frozen=True)
class Forecasts:
    """The forecasts of the window with their bands, and the walk-forward run of each model.

    ``inputs`` is the frame the models were fitted and scored on (empty without a model) and
    ``baselines`` the baseline forecasts before their bands, kept for the hash of the run's data.
    """

    table: pd.DataFrame
    actual: pd.Series
    runs: dict[str, WalkForwardResult]
    inputs: pd.DataFrame
    baselines: pd.DataFrame


def _with_members(models: Sequence[str]) -> dict[str, Spec]:
    """Return the specs of ``models`` and of the members of their averages, the averages last.

    A member that was not asked for is added once, before the averages, so that every average is
    computed from the runs of its members.
    """
    asked = {name: SPECS[name] for name in dict.fromkeys(models)}
    averages = {name: spec for name, spec in asked.items() if isinstance(spec, AverageSpec)}
    specs = {name: spec for name, spec in asked.items() if name not in averages}
    for average_spec in averages.values():
        for member in average_spec.members:
            specs.setdefault(member, SPECS[member])
    return {**specs, **averages}


def compute_forecasts(  # noqa: PLR0913
    snapshot: Snapshot,
    start: date,
    end: date,
    models: Sequence[str] = (),
    *,
    live: bool = False,
    loaders: Loaders = LOCAL,
) -> Forecasts:
    """Forecast the days ``[start, end)`` with the baselines and the learned ``models``.

    An average in ``models`` adds its members to the run, and is the mean of their forecasts. The
    forecasts start ``BAND_DAYS`` before ``start``, so each day of the window has a band. The
    table has only the days of the window: ``day``, ``ts_utc``, one column per model and the
    ``<model>_p10`` and ``<model>_p90`` columns. ``actual`` is the training target of each
    quarter-hour (the price as known at the issue time of the next day).

    With ``live`` the days ``[start, end)`` have no prices yet: the models forecast only them (no
    warm-up, which only models with a band of their own can skip), and their targets are not read.
    """
    first = start - timedelta(days=BAND_DAYS)
    specs = _with_members(models)
    if any(isinstance(spec, DdnnSpec) for spec in specs.values()):
        ddnn.require_torch()
    if any(isinstance(spec, ChronosSpec) for spec in specs.values()):
        chronos.require_chronos()
    if any(isinstance(spec, TabpfnSpec) for spec in specs.values()):
        tabpfn.require_tabpfn()
    model_first = start if live else first
    history_start = min([first, *(spec.first_train_day(model_first) for spec in specs.values())])
    history = days_between(history_start, end)
    target = training_targets(snapshot, days_between(history_start, start if live else end))
    baselines = forecast_baselines(snapshot, days_between(first, end))
    forecasts = baselines
    frame = pd.DataFrame()
    runs: dict[str, WalkForwardResult] = {}
    if specs:
        groups = [
            name
            for name in GROUPS
            if any(
                isinstance(spec, RidgeSpec | TreeSpec | ChronosSpec | TabpfnSpec)
                and name in spec.groups
                for spec in specs.values()
            )
        ]
        frame = build_features(snapshot, history, groups)
        if any(isinstance(spec, LearSpec | DdnnSpec) for spec in specs.values()):
            # One row per day, repeated on its quarter-hours: a day is complete for LEAR when all
            # of its inputs are known, as for Ridge.
            inputs = build_lear_inputs(snapshot, history).drop(columns="available_at")
            frame = frame.merge(inputs, on="day", how="left")
        frame["target"] = frame["ts_utc"].map(target)
        frame["fallback"] = frame["ts_utc"].map(forecasts.set_index("ts_utc")[REFERENCE])
        for name, spec in specs.items():
            if isinstance(spec, AverageSpec):
                runs[name] = average(name, spec, runs)
            else:
                runs[name] = walk_forward(name, spec, frame, model_first, end, loaders)
            forecasts = forecasts.merge(runs[name].forecasts, on=["day", "ts_utc"], how="left")
    table = add_bands(forecasts, target, [*MODELS, *specs], start)
    return Forecasts(table, target, runs, frame, baselines)


def _header(run_id: int, git: GitState, cutoff: datetime, digest: str) -> str:
    """Return the first line of the report: the run, the code and the data it used."""
    commit = git.sha[:SHORT_HASH] + (" dirty" if git.dirty else "")
    return (
        f"Run {run_id}, git {commit}, data cut-off {cutoff.isoformat()}, data {digest[:SHORT_HASH]}"
    )


def run_backtest(  # noqa: PLR0913
    conn: Connection,
    start: date,
    end: date,
    out_dir: Path,
    models: Sequence[str] = (),
    *,
    cutoff: datetime | None = None,
) -> Path:
    """Score the baselines and the learned ``models`` on the delivery days ``[start, end)``.

    Returns the report.

    Reads only what was retrieved by ``cutoff`` (default: now), so a rerun with the same cut-off
    reads the same data. Writes ``report.md`` and ``forecasts.csv`` to
    ``out_dir / "<start>_<end>_<UTC time>"``, with the time as ``YYYYMMDDTHHMMSSZ``, so a rerun
    never replaces an earlier result. The run (code, data hash, cost, scores and model configs) is
    inserted in ``backtest_run`` and its tables in the same transaction as the report is written:
    if the report cannot be written, nothing is recorded. The report starts with the run id.
    """
    began = time.monotonic()
    if end > HOLDOUT_START:
        msg = (
            f"end {end} is after {HOLDOUT_START}: "
            "the holdout stays unseen until Phase 4 picks a model"
        )
        raise HoldoutError(msg)
    # A run that cannot be traced is not worth computing.
    git = git_state()
    lock = lock_sha256()
    snapshot = Snapshot(conn, cutoff or datetime.now(UTC))
    result = compute_forecasts(snapshot, start, end, models)
    forecasts = result.table
    actual = actual_prices(snapshot, start, end)
    text, overall, intervals = _report(start, end, forecasts, actual, result.runs)
    digest = data_sha256(
        {
            "inputs": result.inputs,
            "baselines": result.baselines,
            "target": result.actual,
            "actual": actual,
        }
    )
    folder = out_dir / f"{start}_{end}_{datetime.now(UTC):%Y%m%dT%H%M%SZ}"
    configs = {
        **{name: {"kind": "baseline"} for name in MODELS},
        **{name: model_config(SPECS[name]) for name in result.runs},
    }
    record = RunRecord(
        git_sha=git.sha,
        git_dirty=git.dirty,
        lock_sha256=lock,
        data_cutoff=snapshot.cutoff,
        data_sha256=digest,
        window_start=start,
        window_end=end,
        duration_seconds=time.monotonic() - began,
        peak_memory_mb=peak_memory_mb(),
        folder=folder.name,
    )
    with conn.transaction():
        run_id = insert_run(conn, record, overall, intervals, configs)
        folder.mkdir(parents=True)
        forecasts.to_csv(folder / "forecasts.csv", index=False)
        report = folder / "report.md"
        report.write_text(
            _header(run_id, git, snapshot.cutoff, digest) + "\n\n" + text, encoding="utf-8"
        )
    for row in overall[overall["scope"] == "all"].itertuples():
        logger.info("%s: MAE %.2f, rMAE %.3f", row.model, row.mae, row.rmae)
    logger.info("run %d recorded", run_id, extra={"run_id": run_id})
    return report
