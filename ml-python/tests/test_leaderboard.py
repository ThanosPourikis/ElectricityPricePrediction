"""The leaderboard of recorded runs, with invented forecasts and values worked out by hand."""

from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd
import pytest
from helpers import NO_CONNECTION

from epp.backtest import leaderboard
from epp.backtest.leaderboard import (
    LeaderboardError,
    build_leaderboard,
    load_run,
    merge_runs,
    write_leaderboard,
)
from epp.backtest.run import HoldoutError, NoScoredDaysError
from epp.slots import intervals
from epp.store.observations import Snapshot

CUTOFF = "2026-12-16T00:00:00+02:00"
DAYS = ["2025-09-30", *(f"2025-12-{n:02d}" for n in range(1, 11))]
ACTUAL = 100.0


def _stamps(day: str) -> list[pd.Timestamp]:
    return list(intervals(date.fromisoformat(day)))


def _frame(errors: dict[str, float], days: list[str] = DAYS) -> pd.DataFrame:
    """Forecasts whose error is ``errors`` on every day, plus or minus 1 EUR on alternate days.

    The band of each model is its forecast minus and plus 20.
    """
    rows = []
    for day in days:
        wobble = 1.0 if int(day[-2:]) % 2 else -1.0
        for ts in _stamps(day):
            row: dict[str, object] = {"ts_utc": ts, "day": day}
            for model, error in errors.items():
                value = ACTUAL + error + (wobble if model == "good" else 0.0)
                row |= {model: value, f"{model}_p10": value - 20, f"{model}_p90": value + 20}
            rows.append(row)
    return pd.DataFrame(rows)


def _actual(days: list[str] = DAYS) -> pd.Series:
    stamps = [ts for day in days for ts in _stamps(day)]
    return pd.Series(ACTUAL, index=pd.DatetimeIndex(stamps))


def _folder(
    root: Path, name: str, frame: pd.DataFrame, *, number: int = 1, cutoff: str = CUTOFF
) -> Path:
    folder = root / name
    folder.mkdir()
    header = f"Run {number}, git 0123456789ab, data cut-off {cutoff}, data 0123456789ab"
    (folder / "report.md").write_text(header + "\n\n# Backtest\n", encoding="utf-8")
    frame.to_csv(folder / "forecasts.csv", index=False)
    return folder


BASE = {"lear": 10.0, "epf_naive": 20.0}


def _runs(
    tmp_path: Path, first: pd.DataFrame, second: pd.DataFrame
) -> list[leaderboard.RecordedRun]:
    return [
        load_run(_folder(tmp_path, "a", first)),
        load_run(_folder(tmp_path, "b", second, number=2)),
    ]


def _cells(text: str, first: str) -> list[str]:
    """The cells of the first table row that starts with ``first``."""
    line = next(line for line in text.splitlines() if line.startswith(f"| {first} |"))
    return [cell.strip() for cell in line.strip("|").split("|")]


def test_two_runs_are_merged_on_the_days_both_scored(tmp_path: Path) -> None:
    first = _frame(BASE)
    second = _frame({**BASE, "good": 5.0}, DAYS[1:])
    second.loc[second["day"] == "2025-12-10", "good_p90"] = None
    merged = merge_runs(_runs(tmp_path, first, second))
    assert sorted(merged["day"].unique()) == DAYS[1:-1]
    assert set(merged.columns) >= {"lear", "epf_naive", "good", "good_p10", "good_p90"}
    assert len(merged) == 96 * 9


def test_the_scores_match_the_hand_calculation_and_are_sorted_by_mae(tmp_path: Path) -> None:
    frame = _frame({**BASE, "good": 5.0})
    runs = _runs(tmp_path, frame, frame)
    text = build_leaderboard(runs, merge_runs(runs), _actual())
    everything = text.split("## All common days")[1].split("## From 2025-10-01")[0]
    # good: errors 6 on the 5 odd December days and 4 on the 6 others (2025-09-30 is even).
    # MAE (5 * 6 + 6 * 4) / 11 = 4.91, rMAE 4.91 / 20. Its P10 is the price minus 15 or 14:
    # loss 0.1 * (20 - error); P90 loss 0.1 * (20 + error); the mean of the two is 2.
    assert _cells(everything, "good")[1:] == ["4.91", "0.245", "2.00", "100.0", "11"]
    # lear: errors 10: P10 loss 0.1 * 10 = 1, P90 loss 0.1 * 30 = 3.
    assert _cells(everything, "lear")[1:] == ["10.00", "0.500", "2.00", "100.0", "11"]
    assert _cells(everything, "epf_naive")[1:] == ["20.00", "1.000", "2.00", "100.0", "11"]
    ranking = [line.split("|")[1].strip() for line in everything.splitlines() if "| 11 |" in line]
    assert ranking == ["good", "lear", "epf_naive"]
    assert "- Beat lear: good. Do not beat lear: epf_naive." in everything
    assert "- Beat epf_naive: good, lear. Do not beat epf_naive: none." in everything
    assert "- Lowest MAE: good. Not clearly better than: no other model." in everything
    # The model itself has no test against itself.
    assert _cells(everything.split("Diebold-Mariano")[1], "lear")[1] == ""


def test_the_later_scopes_drop_the_earlier_days_and_say_when_they_are_the_same(
    tmp_path: Path,
) -> None:
    frame = _frame({**BASE, "good": 5.0})
    runs = _runs(tmp_path, frame, frame)
    text = build_leaderboard(runs, merge_runs(runs), _actual())
    later = text.split("## From 2025-10-01 (15 minute prices)")[1].split("## From 2025-11-01")[0]
    assert _cells(later, "good")[-1] == "10"
    assert _cells(later, "good")[1] == "5.00"
    assert 'The same days as "From 2025-10-01 (15 minute prices)" above.' in text


def test_a_tie_is_not_a_win(tmp_path: Path) -> None:
    frame = _frame({**BASE, "twin": 10.0})
    runs = _runs(tmp_path, frame, frame)
    text = build_leaderboard(runs, merge_runs(runs), _actual())
    assert "- Beat lear: none. Do not beat lear: twin, epf_naive." in text
    assert "Not clearly better than: twin." in text


def test_runs_with_different_cutoffs_are_refused(tmp_path: Path) -> None:
    runs = [
        load_run(_folder(tmp_path, "a", _frame(BASE))),
        load_run(_folder(tmp_path, "b", _frame(BASE), cutoff="2026-12-17T00:00:00+02:00")),
    ]
    with pytest.raises(LeaderboardError, match="different data cut-offs"):
        merge_runs(runs)


@pytest.mark.parametrize("column", ["lear", "lear_p90"])
def test_a_model_that_differs_between_two_runs_is_refused_naming_both(
    tmp_path: Path, column: str
) -> None:
    second = _frame(BASE)
    second.loc[second.index == 3, column] += 0.02
    with pytest.raises(LeaderboardError, match=r"lear differs between .*a and .*b .*0\.0200"):
        merge_runs(_runs(tmp_path, _frame(BASE), second))


def test_rounding_differences_are_accepted_and_the_first_run_is_kept(tmp_path: Path) -> None:
    second = _frame(BASE)
    second.loc[second.index == 3, "lear"] += 0.005
    merged = merge_runs(_runs(tmp_path, _frame(BASE), second))
    assert merged["lear"].tolist() == _frame(BASE)["lear"].tolist()


@pytest.mark.parametrize(
    ("day", "stamp"),
    [("2026-07-01", "2026-07-01T10:00Z"), ("2026-06-30", "2026-06-30T22:00Z")],
)
def test_a_run_with_a_holdout_day_or_timestamp_is_refused(
    tmp_path: Path, day: str, stamp: str
) -> None:
    frame = _frame(BASE)
    frame.loc[frame.index == 0, "day"] = day
    frame.loc[frame.index == 0, "ts_utc"] = pd.Timestamp(stamp)
    with pytest.raises(HoldoutError, match="holdout stays unseen"):
        load_run(_folder(tmp_path, "a", frame))


def test_a_folder_that_is_not_a_run_is_refused(tmp_path: Path) -> None:
    with pytest.raises(LeaderboardError, match="cannot read the run"):
        load_run(tmp_path / "nothing")
    folder = _folder(tmp_path, "a", _frame(BASE))
    (folder / "report.md").write_text("# Backtest\n", encoding="utf-8")
    with pytest.raises(LeaderboardError, match="does not name a run"):
        load_run(folder)


def test_a_forecast_without_its_band_is_refused(tmp_path: Path) -> None:
    with pytest.raises(LeaderboardError, match="no column lear_p90"):
        load_run(_folder(tmp_path, "a", _frame(BASE).drop(columns="lear_p90")))


@pytest.mark.parametrize("damage", ["short", "repeated", "mislabelled"])
def test_a_day_without_its_quarter_hours_is_refused(tmp_path: Path, damage: str) -> None:
    frame = _frame(BASE)
    if damage == "short":
        frame = frame.iloc[:-1]
    elif damage == "repeated":
        frame = pd.concat([frame, frame.head(1)])
    else:
        frame.loc[frame.index == 0, "day"] = "2025-12-10"
    with pytest.raises(LeaderboardError, match=r"does not have its 96 quarter-hours"):
        load_run(_folder(tmp_path, "a", frame))


def test_the_spring_day_has_92_quarter_hours(tmp_path: Path) -> None:
    assert len(load_run(_folder(tmp_path, "a", _frame(BASE, ["2026-03-29"]))).forecasts) == 92


def test_runs_without_a_common_day_are_refused(tmp_path: Path) -> None:
    with pytest.raises(NoScoredDaysError):
        merge_runs(_runs(tmp_path, _frame(BASE, DAYS[:2]), _frame(BASE, DAYS[2:])))


@pytest.mark.parametrize(("blank", "holder", "other"), [("second", "a", "b"), ("first", "b", "a")])
def test_a_shared_model_that_only_one_run_has_on_a_day_is_named(
    tmp_path: Path, blank: str, holder: str, other: str
) -> None:
    frames = {"first": _frame(BASE), "second": _frame(BASE)}
    frames[blank].loc[frames[blank]["day"] == "2025-12-03", "lear"] = None
    message = f"lear has a forecast in .*{holder} and none in .*{other} for 96 intervals"
    with pytest.raises(LeaderboardError, match=message):
        merge_runs(_runs(tmp_path, frames["first"], frames["second"]))


def test_no_excluded_day_is_one_sentence(tmp_path: Path) -> None:
    frame = _frame(BASE, DAYS[1:])
    runs = _runs(tmp_path, frame, frame)
    text = build_leaderboard(runs, merge_runs(runs), _actual(DAYS[1:]))
    assert "The runs have 10 days and none is excluded." in text


def test_every_excluded_day_is_reported_with_its_reason_and_logged(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    first = _frame(BASE)
    first = first[first["day"] != "2025-12-05"]
    second = _frame({"good": 5.0, **BASE}, DAYS[1:])
    second.loc[second["day"].isin(["2025-12-02", "2025-12-03"]), "good"] = None
    runs = _runs(tmp_path, first, second)
    merged = merge_runs(runs)
    actual = _actual([day for day in DAYS if day != "2025-12-04"])
    text = build_leaderboard(runs, merged, actual)
    # 2025-09-30 to 2025-12-10 is 72 days; the runs have 11 of them.
    assert "The runs have 72 days and 66 are excluded." in text
    assert "- 61 days, 2025-10-01 to 2025-11-30: in no run." in text
    assert "- 1 days, 2025-12-05 to 2025-12-05: missing in run `a`." in text
    assert "- 1 days, 2025-09-30 to 2025-09-30: missing in run `b`." in text
    assert "- 2 days, 2025-12-02 to 2025-12-03: no forecast of good in run `b`." in text
    assert "- 1 days, 2025-12-04 to 2025-12-04: missing price." in text
    warnings = [r.getMessage() for r in caplog.records if r.levelname == "WARNING"]
    assert "1 days excluded (missing price), from 2025-12-04 to 2025-12-04" in warnings
    assert any("no forecast of good in run `b`" in message for message in warnings)


def test_without_lear_there_is_nothing_to_test_against(tmp_path: Path) -> None:
    runs = [load_run(_folder(tmp_path, "a", _frame({"epf_naive": 20.0})))]
    with pytest.raises(LeaderboardError, match="no forecasts of lear"):
        build_leaderboard(runs, merge_runs(runs), _actual())


def test_the_prices_are_read_at_the_cutoff_of_the_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[datetime, date, date]] = []

    def fake_actual(snapshot: Snapshot, start: date, end: date) -> pd.Series:
        calls.append((snapshot.cutoff, start, end))
        return _actual()

    monkeypatch.setattr(leaderboard, "actual_prices", fake_actual)
    folder = _folder(tmp_path, "a", _frame(BASE))
    path = write_leaderboard(NO_CONNECTION, [folder], tmp_path / "out")
    # From 365 days before the first day, for the spike thresholds.
    assert calls == [(datetime.fromisoformat(CUTOFF), date(2024, 9, 30), date(2025, 12, 11))]
    assert path.name == "leaderboard.md"
    assert "- `a`: Run 1, git 0123456789ab" in path.read_text(encoding="utf-8")


def test_the_holdout_is_refused_before_any_price_is_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_read(*_args: object) -> pd.Series:
        pytest.fail("read prices")

    monkeypatch.setattr(leaderboard, "actual_prices", no_read)
    folder = _folder(tmp_path, "a", _frame(BASE, ["2026-07-02"]))
    with pytest.raises(HoldoutError):
        write_leaderboard(NO_CONNECTION, [folder], tmp_path / "out")
    assert not (tmp_path / "out").exists()


def test_the_price_regimes_are_reported_when_the_year_before_is_known(tmp_path: Path) -> None:
    frame = _frame(BASE, ["2025-12-01"])
    runs = _runs(tmp_path, frame, frame)
    before = [str(date(2025, 12, 1) - timedelta(days=back)) for back in range(1, 366)]
    actual = _actual([*before, "2025-12-01"])
    text = build_leaderboard(runs, merge_runs(runs), actual)
    regimes = text.split("## Price regimes")[1]
    assert "not to select a model" in regimes
    assert "### Negative or zero prices (price <= 0)\n\nNo interval." in regimes
    assert "96 intervals on 1 days." in regimes
    assert _cells(regimes, "lear")[1:3] == ["10.00", "10.00"]
    assert "## Price regimes" not in build_leaderboard(
        runs, merge_runs(runs), _actual(["2025-12-01"])
    )
