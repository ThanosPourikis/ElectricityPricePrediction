import json
from collections.abc import Callable
from contextlib import nullcontext
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from epp.cli import main

SECRET = "pa%zzw0rd"  # noqa: S105
BAD_URL = f"postgresql://epp:{SECRET}@127.0.0.1:1/epp"


def _records(root: Path) -> list[dict[str, object]]:
    text = (root / "logs" / "epp.log").read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines()]


def test_help_exits_zero_and_logs(isolated_env: Path) -> None:
    with pytest.raises(SystemExit) as excinfo:
        main(["--help"])
    assert excinfo.value.code == 0
    started = [r for r in _records(isolated_env) if r["message"] == "epp started"]
    assert len(started) == 1
    assert "version" in started[0]


def test_info_logs_masked_settings(
    monkeypatch: pytest.MonkeyPatch, isolated_env: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("EPP_DATABASE_URL", BAD_URL)
    assert main(["info"]) == 0
    log_text = (isolated_env / "logs" / "epp.log").read_text(encoding="utf-8")
    assert "log_level" in log_text
    assert SECRET not in log_text
    assert SECRET not in capsys.readouterr().err
    assert "**********" in log_text


def test_no_command_prints_help(capsys: pytest.CaptureFixture[str]) -> None:
    assert main([]) == 0
    assert "usage: epp" in capsys.readouterr().out


def test_ingest_requires_arguments(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as excinfo:
        main(["ingest", "--source", "openmeteo"])
    assert excinfo.value.code == 2
    assert "--start" in capsys.readouterr().err


@pytest.mark.parametrize("bad", [["--source", "nope"], ["--start", "2025-13-01"]])
def test_ingest_rejects_bad_values(bad: list[str]) -> None:
    base = ["ingest", "--source", "all", "--start", "2025-10-25", "--end", "2025-10-27"]
    argv = [*base[:1], *bad, *[a for a in base[1:] if a not in bad]]
    with pytest.raises(SystemExit) as excinfo:
        main(argv)
    assert excinfo.value.code == 2


def test_ingest_rejects_empty_range() -> None:
    argv = ["ingest", "--source", "openmeteo", "--start", "2025-10-27", "--end", "2025-10-27"]
    with pytest.raises(SystemExit) as excinfo:
        main(argv)
    assert excinfo.value.code == 2


def test_ingest_without_database_url_fails_clearly(isolated_env: Path) -> None:
    argv = ["ingest", "--source", "openmeteo", "--start", "2025-10-25", "--end", "2025-10-27"]
    assert main(argv) == 1
    text = (isolated_env / "logs" / "epp.log").read_text(encoding="utf-8")
    assert "EPP_DATABASE_URL is not set" in text


def test_ingest_runs_the_requested_sources(monkeypatch: pytest.MonkeyPatch) -> None:
    from contextlib import nullcontext  # noqa: PLC0415

    from epp import cli  # noqa: PLC0415

    calls: list[tuple[str, object, object]] = []

    def recorder(source: str) -> Callable[..., None]:
        def record(
            _conn: object, _client: object, start: object, end: object, *_rest: object
        ) -> None:
            calls.append((source, start, end))

        return record

    monkeypatch.setattr(cli, "connect", lambda _settings: nullcontext())
    monkeypatch.setattr(cli, "ingest_henex", recorder("henex"))
    monkeypatch.setattr(cli, "ingest_admie", recorder("admie"))
    monkeypatch.setattr(cli, "ingest_openmeteo", recorder("openmeteo"))
    argv = ["ingest", "--source", "all", "--start", "2025-10-25", "--end", "2025-10-27"]
    assert main(argv) == 0
    assert [c[0] for c in calls] == ["henex", "admie", "openmeteo"]
    assert str(calls[0][1]) == "2025-10-25"
    assert str(calls[0][2]) == "2025-10-27"


def test_ingest_with_a_malformed_database_url_does_not_leak_it(
    monkeypatch: pytest.MonkeyPatch,
    isolated_env: Path,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setenv("EPP_DATABASE_URL", BAD_URL)
    argv = ["ingest", "--source", "openmeteo", "--start", "2025-10-25", "--end", "2025-10-27"]
    assert main(argv) == 1
    log_text = (isolated_env / "logs" / "epp.log").read_text(encoding="utf-8")
    assert "could not connect to the database" in log_text
    captured = capsys.readouterr()
    for text in (log_text, captured.out, captured.err, caplog.text):
        assert SECRET not in text
        assert BAD_URL not in text


def test_one_failing_source_does_not_stop_the_others(
    monkeypatch: pytest.MonkeyPatch, isolated_env: Path
) -> None:
    from contextlib import nullcontext  # noqa: PLC0415

    from epp import cli  # noqa: PLC0415
    from epp.errors import EppError  # noqa: PLC0415

    ran: list[str] = []

    def fails(*_args: object) -> None:
        ran.append("admie")
        raise EppError("boom")

    def works(name: str) -> Callable[..., None]:
        return lambda *_args: ran.append(name)

    monkeypatch.setattr(cli, "connect", lambda _settings: nullcontext())
    monkeypatch.setattr(cli, "ingest_henex", works("henex"))
    monkeypatch.setattr(cli, "ingest_admie", fails)
    monkeypatch.setattr(cli, "ingest_openmeteo", works("openmeteo"))
    argv = ["ingest", "--source", "all", "--start", "2025-10-25", "--end", "2025-10-27"]
    assert main(argv) == 1
    assert ran == ["henex", "admie", "openmeteo"]
    text = (isolated_env / "logs" / "epp.log").read_text(encoding="utf-8")
    assert "ingest failed for: admie" in text


def test_a_used_up_budget_is_one_line_without_a_traceback(
    monkeypatch: pytest.MonkeyPatch, isolated_env: Path
) -> None:
    from contextlib import nullcontext  # noqa: PLC0415

    from epp import cli  # noqa: PLC0415
    from epp.ingest.ratelimit import RateBudgetExhaustedError  # noqa: PLC0415

    def stops(*_args: object) -> None:
        msg = "www.admie.gr: the budget is used up"
        raise RateBudgetExhaustedError(msg)

    monkeypatch.setattr(cli, "connect", lambda _settings: nullcontext())
    monkeypatch.setattr(cli, "ingest_admie", stops)
    argv = ["ingest", "--source", "admie", "--start", "2025-10-25", "--end", "2025-10-27"]
    assert main(argv) == 1
    text = (isolated_env / "logs" / "epp.log").read_text(encoding="utf-8")
    assert "ingest of admie stopped: www.admie.gr: the budget is used up" in text
    assert "Traceback" not in text


def test_backtest_requires_arguments_and_a_valid_range(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit) as excinfo:
        main(["backtest", "--start", "2025-10-25"])
    assert excinfo.value.code == 2
    assert "--end" in capsys.readouterr().err
    with pytest.raises(SystemExit) as excinfo:
        main(["backtest", "--start", "2025-10-27", "--end", "2025-10-27"])
    assert excinfo.value.code == 2


def test_backtest_writes_under_the_data_dir_and_logs_the_report(
    monkeypatch: pytest.MonkeyPatch, isolated_env: Path
) -> None:
    from contextlib import nullcontext  # noqa: PLC0415

    from epp import cli  # noqa: PLC0415

    calls: list[tuple[object, object, Path, list[str]]] = []

    def fake_run(
        _conn: object,
        start: object,
        end: object,
        out_dir: Path,
        models: list[str],
        *,
        cutoff: datetime | None,
    ) -> Path:
        assert cutoff is None
        calls.append((start, end, out_dir, models))
        return out_dir / "report.md"

    monkeypatch.setattr(cli, "connect", lambda _settings: nullcontext())
    monkeypatch.setattr(cli, "run_backtest", fake_run)
    assert main(["backtest", "--start", "2025-10-25", "--end", "2025-10-27"]) == 0
    assert [(str(s), str(e)) for s, e, _, _ in calls] == [("2025-10-25", "2025-10-27")]
    assert calls[0][3] == []
    assert calls[0][2] == Path("data") / "backtests"
    text = (isolated_env / "logs" / "epp.log").read_text(encoding="utf-8")
    assert "backtest report written to" in text


def test_backtest_passes_the_models_and_refuses_an_unknown_one(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from contextlib import nullcontext  # noqa: PLC0415

    from epp import cli  # noqa: PLC0415

    calls: list[list[str]] = []

    def fake_run(
        _conn: object,
        _start: object,
        _end: object,
        out_dir: Path,
        models: list[str],
        *,
        cutoff: datetime | None,
    ) -> Path:
        assert cutoff is None
        calls.append(models)
        return out_dir / "report.md"

    monkeypatch.setattr(cli, "connect", lambda _settings: nullcontext())
    monkeypatch.setattr(cli, "run_backtest", fake_run)
    argv = ["backtest", "--start", "2025-10-25", "--end", "2025-10-27", "--models"]
    assert main([*argv, "ridge", "ridge_full", "lear", "lear_short"]) == 0
    assert calls == [["ridge", "ridge_full", "lear", "lear_short"]]
    with pytest.raises(SystemExit) as excinfo:
        main([*argv, "ridge", "lasso"])
    assert excinfo.value.code == 2
    assert "invalid choice" in capsys.readouterr().err


def test_backtest_passes_the_data_cutoff_and_refuses_one_without_a_time_zone(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from contextlib import nullcontext  # noqa: PLC0415

    from epp import cli  # noqa: PLC0415

    cutoffs: list[datetime | None] = []

    def fake_run(
        _conn: object,
        _start: object,
        _end: object,
        out_dir: Path,
        _models: list[str],
        *,
        cutoff: datetime | None,
    ) -> Path:
        cutoffs.append(cutoff)
        return out_dir / "report.md"

    monkeypatch.setattr(cli, "connect", lambda _settings: nullcontext())
    monkeypatch.setattr(cli, "run_backtest", fake_run)
    argv = ["backtest", "--start", "2025-10-25", "--end", "2025-10-27", "--data-cutoff"]
    assert main([*argv, "2026-12-15T17:00:00+02:00"]) == 0
    assert main([*argv, "2026-12-15T15:00:00Z"]) == 0
    assert cutoffs == [
        datetime(2026, 12, 15, 15, tzinfo=UTC),
        datetime(2026, 12, 15, 15, tzinfo=UTC),
    ]
    assert cutoffs[0] is not None
    assert cutoffs[0].utcoffset() == timedelta(hours=2)
    for bad, message in (("2026-12-15T17:00:00", "no time zone"), ("tomorrow", "not a date")):
        with pytest.raises(SystemExit) as excinfo:
            main([*argv, bad])
        assert excinfo.value.code == 2
        assert message in capsys.readouterr().err
    assert len(cutoffs) == 2


def test_backtest_into_the_holdout_fails(
    monkeypatch: pytest.MonkeyPatch, isolated_env: Path
) -> None:
    from contextlib import nullcontext  # noqa: PLC0415

    from epp import cli  # noqa: PLC0415

    monkeypatch.setattr(cli, "connect", lambda _settings: nullcontext())
    assert main(["backtest", "--start", "2026-06-01", "--end", "2026-07-02"]) == 1
    text = (isolated_env / "logs" / "epp.log").read_text(encoding="utf-8")
    assert "holdout stays unseen until Phase 4" in text


def test_report_passes_the_folders_and_logs_the_leaderboard(
    monkeypatch: pytest.MonkeyPatch, isolated_env: Path
) -> None:
    from contextlib import nullcontext  # noqa: PLC0415

    from epp import cli  # noqa: PLC0415

    calls: list[tuple[list[Path], Path]] = []

    def fake_write(_conn: object, runs: list[Path], out_dir: Path) -> Path:
        calls.append((runs, out_dir))
        return out_dir / "leaderboard.md"

    monkeypatch.setattr(cli, "connect", lambda _settings: nullcontext())
    monkeypatch.setattr(cli, "write_leaderboard", fake_write)
    assert main(["report", "one", "two"]) == 0
    assert calls == [([Path("one"), Path("two")], Path("data") / "leaderboards")]
    text = (isolated_env / "logs" / "epp.log").read_text(encoding="utf-8")
    assert "leaderboard written to" in text


def test_report_of_a_folder_that_is_not_a_run_fails(
    monkeypatch: pytest.MonkeyPatch, isolated_env: Path
) -> None:
    from contextlib import nullcontext  # noqa: PLC0415

    from epp import cli  # noqa: PLC0415

    monkeypatch.setattr(cli, "connect", lambda _settings: nullcontext())
    assert main(["report", "nothing"]) == 1
    text = (isolated_env / "logs" / "epp.log").read_text(encoding="utf-8")
    assert "cannot read the run" in text


def test_forecast_and_score_pass_the_day_and_the_model(monkeypatch: pytest.MonkeyPatch) -> None:
    from contextlib import nullcontext  # noqa: PLC0415

    from epp import cli  # noqa: PLC0415

    calls: list[tuple[object, ...]] = []
    monkeypatch.setattr(cli, "connect", lambda _settings: nullcontext())
    monkeypatch.setattr(
        cli, "run_forecast", lambda _, *args, **kw: calls.append((*args, kw["naive"], kw["on"]))
    )
    # Only the daily job reads it: a manual command never goes remote by accident.
    monkeypatch.setenv("EPP_FORECAST_ON", "colab")
    monkeypatch.setattr(cli, "run_score", lambda _conn, *args: calls.append(args))
    assert main(["forecast", "--day", "2025-10-25", "--model", "average_full"]) == 0
    assert main(["forecast", "--day", "2025-10-25", "--model", "average_full", "--naive"]) == 0
    remote = ["forecast", "--day", "2025-10-25", "--model", "average_full", "--on", "desktop"]
    assert main(remote) == 0
    assert main(["score", "--day", "2025-10-25"]) == 0
    day = date(2025, 10, 25)
    assert calls == [
        (day, "average_full", False, "local"),
        (day, "average_full", True, "local"),
        (day, "average_full", False, "desktop"),
        (day,),
    ]


def test_forecast_refuses_a_model_that_needs_a_fit(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as excinfo:
        main(["forecast", "--day", "2025-10-25", "--model", "ridge"])
    assert excinfo.value.code == 2
    assert "invalid choice" in capsys.readouterr().err


def test_forecast_of_a_day_that_is_not_issued_yet_fails(
    monkeypatch: pytest.MonkeyPatch, isolated_env: Path
) -> None:
    from contextlib import nullcontext  # noqa: PLC0415

    from epp import cli  # noqa: PLC0415

    monkeypatch.setattr(cli, "connect", lambda _settings: nullcontext())
    assert main(["forecast", "--day", "2099-01-01", "--model", "chronos"]) == 1
    text = (isolated_env / "logs" / "epp.log").read_text(encoding="utf-8")
    assert "which is in the future" in text


@pytest.mark.parametrize(
    ("setting", "flags", "expected"),
    [
        (None, [], False),
        (None, ["--with-actuals"], True),
        ("false", [], False),
        ("true", [], True),
    ],
)
def test_export_writes_actual_prices_only_when_asked(
    monkeypatch: pytest.MonkeyPatch, setting: str | None, flags: list[str], expected: bool
) -> None:
    from epp import cli  # noqa: PLC0415

    asked: list[bool] = []
    monkeypatch.setattr(cli, "connect", lambda _: nullcontext())

    def record(*_: object, with_actuals: bool, **__: object) -> None:
        asked.append(with_actuals)

    monkeypatch.setattr(cli, "run_export", record)
    if setting is not None:
        monkeypatch.setenv("EPP_EXPORT_WITH_ACTUALS", setting)
    assert main(["export", "--output", "out", *flags]) == 0
    assert asked == [expected]
