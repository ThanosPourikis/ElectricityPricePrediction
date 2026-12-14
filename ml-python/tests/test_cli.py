import json
from pathlib import Path

import pytest

from epp.cli import main

TOKEN = "supersecret-test-token"  # noqa: S105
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
    monkeypatch.setenv("EPP_ENTSOE_API_TOKEN", TOKEN)
    assert main(["info"]) == 0
    log_text = (isolated_env / "logs" / "epp.log").read_text(encoding="utf-8")
    assert "log_level" in log_text
    assert TOKEN not in log_text
    assert TOKEN not in capsys.readouterr().err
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


def test_ingest_entsoe_without_token_fails_clearly(isolated_env: Path) -> None:
    argv = ["ingest", "--source", "entsoe", "--start", "2025-10-25", "--end", "2025-10-27"]
    assert main(argv) == 1
    text = (isolated_env / "logs" / "epp.log").read_text(encoding="utf-8")
    assert "EPP_ENTSOE_API_TOKEN is not set" in text


def test_ingest_without_database_url_fails_clearly(isolated_env: Path) -> None:
    argv = ["ingest", "--source", "openmeteo", "--start", "2025-10-25", "--end", "2025-10-27"]
    assert main(argv) == 1
    text = (isolated_env / "logs" / "epp.log").read_text(encoding="utf-8")
    assert "EPP_DATABASE_URL is not set" in text


def test_ingest_runs_the_requested_sources(monkeypatch: pytest.MonkeyPatch) -> None:
    from contextlib import nullcontext  # noqa: PLC0415

    from epp import cli  # noqa: PLC0415

    calls: list[tuple[str, object, object]] = []

    def fake_entsoe(_conn: object, _client: object, start: object, end: object) -> None:
        calls.append(("entsoe", start, end))

    def fake_weather(_conn: object, _client: object, start: object, end: object) -> None:
        calls.append(("openmeteo", start, end))

    monkeypatch.setattr(cli, "connect", lambda _settings: nullcontext())
    monkeypatch.setattr(cli, "ingest_entsoe", fake_entsoe)
    monkeypatch.setattr(cli, "ingest_openmeteo", fake_weather)
    monkeypatch.setenv("EPP_ENTSOE_API_TOKEN", TOKEN)
    argv = ["ingest", "--source", "all", "--start", "2025-10-25", "--end", "2025-10-27"]
    assert main(argv) == 0
    assert [c[0] for c in calls] == ["openmeteo", "entsoe"]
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
