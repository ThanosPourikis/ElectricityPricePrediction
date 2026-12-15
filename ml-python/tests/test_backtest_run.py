"""The Ridge backtest end to end on generated history: fallback, warm-up and the scores.

One run over a window of 14 days is shared by every test. Its history has three days on which the
load forecast is missing from both its sources (a Monday in the warm-up, and a Monday and a Sunday
in the window), and the price of every day has a later vintage that is 1000 EUR/MWh higher.
"""

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

import numpy as np
import psycopg
import pytest
from conftest import Database
from history import PRICE, Row, history, store, vintage

from epp.backtest.run import Forecasts, compute_forecasts, run_backtest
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
# The prices of the first 7 days have no lags, so those days are not complete.
FIRST_COMPLETE = HISTORY_START + timedelta(days=7)


@dataclass(frozen=True)
class Run:
    """The forecasts of the window and the text of its report."""

    forecasts: Forecasts
    report: str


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
        forecasts = compute_forecasts(conn, START, END, ["ridge"])
        report = run_backtest(conn, START, END, tmp_path_factory.mktemp("backtests"), ["ridge"])
    return Run(forecasts, report.read_text(encoding="utf-8"))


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
