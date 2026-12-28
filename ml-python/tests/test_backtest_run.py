"""The Ridge backtest end to end on generated history: fallback, warm-up and the scores, and what
the run records (its rows, its report line, its data cut-off).

One run over a window of 14 days is shared by every test. Its history has three days on which the
load forecast is missing from both its sources (a Monday in the warm-up, and a Monday and a Sunday
in the window), and the price of every day has a later vintage that is 1000 EUR/MWh higher.
"""

import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import LiteralString

import numpy as np
import pandas as pd
import psycopg
import pytest
from conftest import Database
from helpers import advancing_clock
from history import INPUTS, PRICE, Row, history, issued, snapshot, store, vintage
from psycopg.rows import TupleRow

from epp.backtest.provenance import git_state, lock_sha256
from epp.backtest.run import Forecasts, compute_forecasts, run_backtest
from epp.errors import StoreError
from epp.ingest import admie
from epp.timegrid import MARKET_TZ, day_bounds, days_between

pytestmark = pytest.mark.integration

START, END = date(2025, 9, 15), date(2025, 9, 29)
WARM_UP_START = START - timedelta(days=56)
# A model needs 90 complete days before its first block.
HISTORY_START = WARM_UP_START - timedelta(days=100)
WARM_UP_GAP, MONDAY, SUNDAY = date(2025, 8, 11), date(2025, 9, 22), date(2025, 9, 28)
GAPS = (WARM_UP_GAP, MONDAY, SUNDAY)
LOAD_SERIES = (admie.LOAD_FORECAST_SERIES, admie.LOAD_ISP_SERIES)
# After every issue time of the window.
REVISED_AT = datetime(2025, 12, 1, tzinfo=UTC)
REVISION = 1000.0
# The run reads the data as retrieved by CUTOFF, which is after the revision. LATE is after CUTOFF.
CUTOFF = datetime(2026, 1, 1, tzinfo=UTC)
LATE = datetime(2026, 2, 1, tzinfo=UTC)
LATE_VALUE = 987_654.0
# The prices of the first 7 days have no lags, so those days are not complete.
FIRST_COMPLETE = HISTORY_START + timedelta(days=7)


@dataclass(frozen=True)
class Run:
    """The forecasts of the window and the text of its report."""

    forecasts: Forecasts
    report: str
    report_path: Path
    database_url: str


def _has_load(row: Row) -> bool:
    """Whether a stored row is not a load forecast of one of the days without one."""
    if row[0] not in LOAD_SERIES:
        return True
    return not any(
        day_bounds(day, MARKET_TZ)[0] <= row[1] < day_bounds(day, MARKET_TZ)[1] for day in GAPS
    )


def _revisions() -> Iterator[Row]:
    for day in days_between(HISTORY_START, END):
        yield from vintage(PRICE, day, REVISED_AT, lambda i: REVISION + i)


@pytest.fixture(scope="module")
def run(database: Database, tmp_path_factory: pytest.TempPathFactory) -> Run:
    with psycopg.connect(database.url, autocommit=True) as conn:
        conn.execute("TRUNCATE observation")
        store(conn, (row for row in history(HISTORY_START, END) if _has_load(row)))
        store(conn, _revisions())
        forecasts = compute_forecasts(snapshot(conn, CUTOFF), START, END, ["ridge"])
        report = run_backtest(
            conn, START, END, tmp_path_factory.mktemp("backtests"), ["ridge"], cutoff=CUTOFF
        )
    return Run(forecasts, report.read_text(encoding="utf-8"), report, database.url)


def _rows(text: str, heading: str) -> list[list[str]]:
    """Return the cells of the table rows of the section ``heading`` of the report."""
    section = text.split(f"## {heading}\n", 1)[1].split("\n## ", 1)[0]
    lines = [line for line in section.splitlines() if line.startswith("|")]
    return [[cell.strip() for cell in line.strip("|").split("|")] for line in lines[2:]]


def _complete_days_before(block: date) -> int:
    """The days from the first complete one up to the day before ``block`` that have no gap."""
    return len([day for day in days_between(FIRST_COMPLETE, block) if day not in GAPS])


def test_a_fallback_day_on_a_monday_or_a_weekend_is_the_epf_naive_not_yesterday(run: Run) -> None:
    assert MONDAY.weekday() == 0
    assert SUNDAY.weekday() == 6
    table = run.forecasts.table
    for gap in (MONDAY, SUNDAY):
        day = table[table["day"] == gap]
        np.testing.assert_array_equal(day["ridge"], day["epf_naive"])
        assert not np.allclose(day["ridge"], day["yesterday"])
    other = table[~table["day"].isin(GAPS)]
    assert not np.allclose(other["ridge"], other["epf_naive"])
    assert run.forecasts.runs["ridge"].fallback_days == list(GAPS)


def test_the_warm_up_is_56_days(run: Run) -> None:
    blocks = [block for block, _ in run.forecasts.runs["ridge"].penalties]
    assert blocks[0] == START - timedelta(days=56)
    assert blocks[-1] == START + timedelta(days=7)
    assert len(blocks) == (56 + 14) // 7
    assert set(run.forecasts.table["day"]) == set(days_between(START, END))


def test_the_scores_use_the_latest_price_not_the_training_target(run: Run) -> None:
    rows = {(row[0], row[1]): row for row in _rows(run.report, "Scores")}
    mae = float(rows[("all", "epf_naive")][2])
    # The forecasts are prices of about 80, the latest vintage of the prices is 1000 and more.
    assert mae > 800
    # The training target is the first vintage, with no revision.
    assert (run.forecasts.actual < 500).all()


def test_the_warm_up_is_not_counted_in_the_fallback_penalty_and_training_days_tables(
    run: Run,
) -> None:
    assert _rows(run.report, "Fallback days") == [["ridge", "2"]]
    assert sum(int(row[2]) for row in _rows(run.report, "Penalties")) == 2
    # The two scored blocks, not the 8 before them that only warm up the bands.
    counts = [_complete_days_before(START), _complete_days_before(START + timedelta(days=7))]
    assert counts == [148, 155]
    assert _rows(run.report, "Training days") == [["ridge", "148", "151.5"]]


def _fetch(url: str, query: LiteralString, parameters: tuple[object, ...] = ()) -> list[TupleRow]:
    with psycopg.connect(url) as connection:
        return connection.execute(query, parameters).fetchall()


def _run_row(run: Run, folder: str) -> TupleRow:
    rows = _fetch(run.database_url, "SELECT * FROM backtest_run WHERE folder = %s", (folder,))
    assert len(rows) == 1
    return rows[0]


def test_the_report_starts_with_the_run_the_code_and_the_data(run: Run) -> None:
    row = _run_row(run, run.report_path.parent.name)
    first_line = run.report.split("\n", 1)[0]
    git = git_state()
    commit = git.sha[:12] + (" dirty" if git.dirty else "")
    assert re.fullmatch(
        rf"Run {row[0]}, git {commit}, data cut-off {re.escape(CUTOFF.isoformat())}, "
        rf"data {row[6][:12]}",
        first_line,
    )
    assert run.report.split("\n", 2)[1] == ""
    assert run.report.split("\n", 2)[2].startswith(f"# Backtest {START} to {END}\n")


def test_the_run_row_records_the_code_the_data_and_the_cost(run: Run) -> None:
    row = _run_row(run, run.report_path.parent.name)
    _id, created, sha, dirty, lock, cutoff, digest, start, end, seconds, memory, folder = row
    git = git_state()
    assert (sha, dirty, lock) == (git.sha, git.dirty, lock_sha256())
    assert cutoff == CUTOFF
    assert re.fullmatch(r"[0-9a-f]{64}", digest)
    assert (start, end) == (START, END)
    assert 0 < seconds < 600
    assert memory > 1
    assert folder == run.report_path.parent.name
    assert abs((datetime.now(UTC) - created).total_seconds()) < 3600


def test_the_rows_of_a_run_match_its_report(run: Run) -> None:
    run_id = _run_row(run, run.report_path.parent.name)[0]
    stored = {
        (model, scope): (days, mae, rmse, rmae, pinball, coverage)
        for model, scope, days, mae, rmse, rmae, pinball, coverage in _fetch(
            run.database_url,
            "SELECT model, scope, days, mae, rmse, rmae, pinball_loss, coverage "
            "FROM backtest_score WHERE run_id = %s",
            (run_id,),
        )
    }
    scores = {(r[1], r[0]): r for r in _rows(run.report, "Scores")}
    assert set(stored) == set(scores)
    for key, (days, mae, rmse, rmae, _pinball, _coverage) in stored.items():
        _scope, _model, text_mae, text_rmse, text_rmae, text_days = scores[key]
        assert days == int(text_days)
        assert f"{mae:.2f}" == text_mae
        assert f"{rmse:.2f}" == text_rmse
        assert f"{rmae:.3f}" == text_rmae
    intervals = {(r[1], r[0]): r for r in _rows(run.report, "Prediction intervals")}
    assert intervals
    for key, (*_, pinball, coverage) in stored.items():
        if key in intervals:
            assert f"{pinball:.2f}" == intervals[key][2]
            assert f"{coverage:.1f}" == intervals[key][3]
        else:
            assert pinball is None
            assert coverage is None
    # Every scope of the intervals is also a scope of the scores, and some scores have none.
    assert set(intervals) < set(stored)
    configs = dict(
        _fetch(
            run.database_url,
            "SELECT model, config FROM backtest_model WHERE run_id = %s",
            (run_id,),
        )
    )
    assert configs == {
        "yesterday": {"kind": "baseline"},
        "last_week": {"kind": "baseline"},
        "epf_naive": {"kind": "baseline"},
        "ridge": {"kind": "ridge", "groups": ["base"], "train_days": 365},
    }


def _late_vintages() -> Iterator[Row]:
    """A correction of every input, retrieved after CUTOFF but out one minute after the original."""
    for day in days_between(HISTORY_START, END):
        for series in INPUTS:
            published = issued(series, day) + timedelta(minutes=1)
            for row in vintage(series, day, published, lambda i: LATE_VALUE + i):
                yield (*row[:6], LATE)


def _stored_scores(run: Run, folder: str) -> list[TupleRow]:
    return _fetch(
        run.database_url,
        "SELECT model, scope, days, mae, rmse, rmae, pinball_loss, coverage "
        "FROM backtest_score s JOIN backtest_run r ON r.id = s.run_id WHERE r.folder = %s "
        "ORDER BY model, scope",
        (folder,),
    )


def test_a_vintage_retrieved_after_the_cutoff_changes_no_forecast_and_no_score(
    run: Run, tmp_path: Path
) -> None:
    first = run.report_path
    with psycopg.connect(run.database_url, autocommit=True) as conn:
        store(conn, _late_vintages())
        # The late vintages are in the data: without the cut-off they change the baselines.
        with_late = compute_forecasts(snapshot(conn, LATE), START, END).table
        assert not np.allclose(with_late["yesterday"], run.forecasts.table["yesterday"])
        again = run_backtest(conn, START, END, tmp_path, ["ridge"], cutoff=CUTOFF)
    assert again.parent.name != first.parent.name
    before, after = _run_row(run, first.parent.name), _run_row(run, again.parent.name)
    assert before[0] != after[0]
    # The same code and data: same cut-off, same hash, same scores, same forecasts.
    assert before[5] == after[5] == CUTOFF
    assert before[6] == after[6]
    assert _stored_scores(run, first.parent.name) == _stored_scores(run, again.parent.name)
    assert (
        first.with_name("forecasts.csv").read_bytes()
        == again.with_name("forecasts.csv").read_bytes()
    )
    assert run.report.split("\n", 1)[1] == again.read_text(encoding="utf-8").split("\n", 1)[1]


def test_a_failed_report_write_leaves_no_rows(
    run: Run, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tables = ("backtest_run", "backtest_score", "backtest_model")
    # The folder name has the second of the run: a second that no earlier run has used.
    advancing_clock(monkeypatch)
    counts = [_fetch(run.database_url, f"SELECT count(*) FROM {t}") for t in tables]  # noqa: S608

    def refuse(*_args: object, **_kwargs: object) -> None:
        msg = "disk full"
        raise OSError(msg)

    monkeypatch.setattr(pd.DataFrame, "to_csv", refuse)
    with (
        psycopg.connect(run.database_url, autocommit=True) as conn,
        pytest.raises(OSError, match="disk full"),
    ):
        run_backtest(conn, START, END, tmp_path, cutoff=CUTOFF)
    assert [_fetch(run.database_url, f"SELECT count(*) FROM {t}") for t in tables] == counts  # noqa: S608


def test_a_run_whose_rows_cannot_be_inserted_writes_no_report(
    run: Run, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    advancing_clock(monkeypatch)
    with psycopg.connect(run.database_url, autocommit=True) as conn:
        conn.execute("ALTER TABLE backtest_score ADD CONSTRAINT never CHECK (false) NOT VALID")
        try:
            with pytest.raises(StoreError, match="insert_run failed"):
                run_backtest(conn, START, END, tmp_path, cutoff=CUTOFF)
        finally:
            conn.execute("ALTER TABLE backtest_score DROP CONSTRAINT never")
    assert list(tmp_path.iterdir()) == []
