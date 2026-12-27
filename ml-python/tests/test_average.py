"""The equal-weight average of pretrained models: the rule on hand-made runs, and the specs."""

from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from epp.backtest.run import _averages, _with_members
from epp.backtest.walk_forward import AverageRowsError, WalkForwardResult, average
from epp.models import SPECS
from epp.models.average import SPECS as AVERAGES
from epp.models.average import AverageSpec
from epp.models.chronos import ChronosSpec
from epp.models.tabpfn import TabpfnSpec

DAYS = [date(2025, 11, 10), date(2025, 11, 11), date(2025, 11, 12)]
SPEC = AverageSpec(("chronos", "tabpfn"))


def _run(
    name: str, base: float, fell_back: list[date], days: list[date] = DAYS
) -> WalkForwardResult:
    """Return a run with 2 rows a day: forecast ``base`` (+0, +1), band 2 below and 3 above it.

    A fallback day has the EPF naive forecast 1000 and no band.
    """
    rows = []
    for day in days:
        midnight = pd.Timestamp(day, tz="UTC")
        for row in range(2):
            ts = midnight + pd.Timedelta(minutes=15 * row)
            if day in fell_back:
                rows.append((day, ts, 1000.0 + row, np.nan, np.nan))
            else:
                rows.append((day, ts, base + row, base + row - 2, base + row + 3))
    frame = pd.DataFrame(rows, columns=["day", "ts_utc", name, f"{name}_p10", f"{name}_p90"])
    return WalkForwardResult(frame, list(fell_back), [], [], [], [], [])


def test_the_average_is_the_mean_of_the_forecasts_and_of_the_bands() -> None:
    runs = {"chronos": _run("chronos", 10.0, []), "tabpfn": _run("tabpfn", 20.0, [])}
    result = average("average", SPEC, runs)
    assert list(result.forecasts.columns) == [
        "day",
        "ts_utc",
        "average",
        "average_p10",
        "average_p90",
    ]
    assert result.forecasts["average"].tolist() == [15.0, 16.0] * 3
    assert result.forecasts["average_p10"].tolist() == [13.0, 14.0] * 3
    assert result.forecasts["average_p90"].tolist() == [18.0, 19.0] * 3
    assert result.fallback_days == []
    assert result.training_days == []


def test_a_day_that_one_member_fell_back_on_is_the_other_member() -> None:
    runs = {
        "chronos": _run("chronos", 10.0, [DAYS[1]]),
        "tabpfn": _run("tabpfn", 20.0, []),
    }
    result = average("average", SPEC, runs).forecasts
    day = result[result["day"] == DAYS[1]]
    assert day["average"].tolist() == [20.0, 21.0]
    assert day["average_p10"].tolist() == [18.0, 19.0]
    assert day["average_p90"].tolist() == [23.0, 24.0]
    other = result[result["day"] == DAYS[0]]
    assert other["average"].tolist() == [15.0, 16.0]
    assert average("average", SPEC, runs).fallback_days == []


def test_a_day_that_every_member_fell_back_on_is_the_first_member_without_a_band() -> None:
    runs = {
        "chronos": _run("chronos", 10.0, [DAYS[2]]),
        "tabpfn": _run("tabpfn", 20.0, [DAYS[2], DAYS[0]]),
    }
    result = average("average", SPEC, runs)
    day = result.forecasts[result.forecasts["day"] == DAYS[2]]
    assert day["average"].tolist() == [1000.0, 1001.0]
    assert day[["average_p10", "average_p90"]].isna().all().all()
    assert result.fallback_days == [DAYS[2]]
    # DAYS[0] is a fallback day of the second member only.
    first = result.forecasts[result.forecasts["day"] == DAYS[0]]
    assert first["average"].tolist() == [10.0, 11.0]
    assert first["average_p10"].notna().all()


def test_members_that_cover_other_rows_are_an_error() -> None:
    runs = {
        "chronos": _run("chronos", 10.0, []),
        "tabpfn": _run("tabpfn", 20.0, [], DAYS[:2]),
    }
    with pytest.raises(AverageRowsError, match="tabpfn and chronos do not forecast the same rows"):
        average("average", SPEC, runs)


def test_every_average_has_members_with_a_band_of_their_own() -> None:
    assert set(AVERAGES) == {"average", "average_full"}
    for spec in AVERAGES.values():
        assert len(spec.members) == 2
        assert all(isinstance(SPECS[member], ChronosSpec | TabpfnSpec) for member in spec.members)
        block = date(2025, 12, 1)
        assert spec.first_train_day(block) == min(
            SPECS[member].first_train_day(block) for member in spec.members
        )
    assert AVERAGES["average_full"].members == ("chronos", "tabpfn_full")


def test_the_first_train_day_is_the_earliest_of_the_members() -> None:
    block = date(2025, 12, 1)
    # Chronos-2 reads 84 days, TabPFN-2 365.
    assert AVERAGES["average"].first_train_day(block) == block - timedelta(days=365)


def test_an_average_adds_its_members_once_before_it() -> None:
    assert list(_with_members(["average"])) == ["chronos", "tabpfn", "average"]
    assert list(_with_members(["average", "tabpfn", "average_full", "ridge"])) == [
        "tabpfn",
        "ridge",
        "chronos",
        "tabpfn_full",
        "average",
        "average_full",
    ]


def test_the_report_says_what_is_averaged_and_what_the_band_is() -> None:
    text = _averages({"average": AVERAGES["average"], "average_full": AVERAGES["average_full"]})
    assert (
        "average is the mean of chronos and tabpfn; average_full is the mean of chronos and" in text
    )
    assert "equal weights, nothing fitted" in text
    assert "mean of the 10% and 90% quantiles" in text
