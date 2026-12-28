"""Unit tests of the export checks and of the file writing."""

import json
import os
import stat
from contextlib import nullcontext
from pathlib import Path

import pandas as pd
import pytest

from epp import cli
from epp.jobs import charts, export

STATUS = {
    "schema_version": 1,
    "generated_at": "2026-10-27T08:05:00Z",
    "sources": {
        "henex": {"last_ingest_at": "2026-10-27T07:30:00Z"},
        "admie": {"last_ingest_at": None},
        "openmeteo": {"last_ingest_at": None},
    },
    "last_forecast_at": None,
    "fallback_days": ["2026-10-26"],
}


def test_a_valid_document_is_serialised() -> None:
    assert json.loads(export._serialise("status", STATUS)) == STATUS


@pytest.mark.parametrize(
    "change",
    [
        {"extra": 1},
        {"generated_at": "2026-13-27T08:05:00Z"},  # the pattern fits, the format does not
        {"fallback_days": ["2026-02-30"]},
        {"last_forecast_at": float("nan")},
    ],
)
def test_a_document_that_does_not_fit_is_refused(change: dict[str, object]) -> None:
    with pytest.raises(export.ExportError, match=r"status\.json"):
        export._serialise("status", {**STATUS, **change})


@pytest.mark.parametrize("days", [["2026-10-27", "2026-10-26"], ["2026-10-26", "2026-10-26"]])
def test_days_out_of_order_or_twice_are_refused(days: list[str]) -> None:
    with pytest.raises(export.ExportError, match="order"):
        export._check_days("status.json", days)


def test_the_files_are_readable_by_others_and_replaced(tmp_path: Path) -> None:
    directory = tmp_path / "new" / "site"
    export._write(directory, {"status": "old"})
    export._write(directory, {"status": "new", "scores": "{}"})
    assert (directory / "status.json").read_text() == "new"
    assert sorted(p.name for p in directory.iterdir()) == ["scores.json", "status.json"]
    for path in directory.iterdir():
        assert stat.S_IMODE(path.stat().st_mode) == 0o644
    assert stat.S_IMODE(directory.stat().st_mode) == 0o755


def test_a_failing_write_replaces_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    export._write(tmp_path, {"status": "old", "scores": "old"})
    calls: list[int] = []

    def full_disk(_descriptor: int) -> None:
        calls.append(1)
        if len(calls) > 1:
            raise OSError(28, "No space left on device")

    monkeypatch.setattr(export.os, "fsync", full_disk)
    with pytest.raises(export.ExportError, match="No space left"):
        export._write(tmp_path, {"status": "new", "scores": "new"})
    assert (tmp_path / "status.json").read_text() == "old"
    assert (tmp_path / "scores.json").read_text() == "old"
    assert len(list(tmp_path.iterdir())) == 2


def test_every_new_folder_is_open_to_the_web_server(tmp_path: Path) -> None:
    before = os.umask(0o077)
    try:
        export._write(tmp_path / "a" / "b", {"status": "new"})
    finally:
        os.umask(before)
    for folder in (tmp_path / "a", tmp_path / "a" / "b"):
        assert folder.stat().st_mode & 0o777 == 0o755


def test_a_failing_rename_names_the_replaced_files(tmp_path: Path) -> None:
    (tmp_path / "scores.json").mkdir()
    with pytest.raises(export.ExportError, match=r"replaced: status\.json\)"):
        export._write(tmp_path, {"status": "new", "scores": "new"})
    assert {p.name for p in tmp_path.iterdir()} == {"status.json", "scores.json"}


@pytest.mark.parametrize(("flags", "wanted"), [([], False), (["--with-actuals"], True)])
def test_export_passes_the_directory_and_the_flag(
    monkeypatch: pytest.MonkeyPatch, flags: list[str], wanted: bool
) -> None:
    calls: list[tuple[Path, bool, list[Path], list[Path], bool]] = []

    def record(
        _conn: object,
        directory: Path,
        *,
        with_actuals: bool,
        leaderboard_runs: list[Path],
        history_runs: list[Path],
        all_months: bool,
    ) -> None:
        calls.append((directory, with_actuals, leaderboard_runs, history_runs, all_months))

    monkeypatch.setattr(cli, "connect", lambda _settings: nullcontext())
    monkeypatch.setattr(cli, "run_export", record)
    runs = ["--leaderboard-run", "a", "--leaderboard-run", "b"]
    assert cli.main(["export", "--output", "site", *flags]) == 0
    assert cli.main(["export", "--output", "site", *flags, *runs]) == 0
    more = ["--history-run", "c", "--all-months"]
    assert cli.main(["export", "--output", "site", *flags, *runs, *more]) == 0
    both = [Path("a"), Path("b")]
    assert calls == [
        (Path("site"), wanted, [], [], False),
        (Path("site"), wanted, both, [], False),
        (Path("site"), wanted, both, [Path("c")], True),
    ]


def test_numbers_are_rounded_and_whole_ones_have_no_decimals() -> None:
    values = pd.Series([1.234, 5.0, -0.001, float("nan")])
    assert json.dumps(charts._numbers(values, 2)) == "[1.23, 5, 0, null]"


_PRICED = {"market-daily", "model-epf_naive-2025", "model-lear-2025", "models-index"}
# An older layout, and a live file that this run does not write.
_OLD = {"model-lear", "market-2020-01", "forecasts", "live-chronos-2025"}


@pytest.mark.parametrize(
    ("with_actuals", "all_models", "stale"),
    [
        (False, False, _OLD | _PRICED),
        (False, True, _OLD | _PRICED | {"model-ridge-2025"}),
        (True, False, _OLD),
        (True, True, _OLD | {"model-epf_naive-2025", "model-lear-2025", "model-ridge-2025"}),
    ],
)
def test_the_stale_files(
    tmp_path: Path, with_actuals: bool, all_models: bool, stale: set[str]
) -> None:
    for name, text in {
        "market-daily": "{}",
        "market-recent": "{}",
        "market-months": "{}",
        "market-2020-01": "{}",
        "market-2025-01": "{}",
        "models-index": "{}",
        "model-errors": "{}",
        "model-lear": "{}",  # without a year: an older layout
        "model-epf_naive-2025": "{}",
        "model-lear-2025": '{"actual":[1]}',
        "model-ridge-2025": "{}",
        "model-written-2025": "{}",
        "forecasts": "{}",
        "live-chronos-2025": "{}",
        "live-written-2025": "{}",
    }.items():
        (tmp_path / f"{name}.json").write_text(text)
    found = export._stale(
        tmp_path,
        {"model-written-2025": "", "live-written-2025": ""},
        ["2025-01"],
        with_actuals=with_actuals,
        all_models=all_models,
    )
    assert {path.stem for path in found} == stale
