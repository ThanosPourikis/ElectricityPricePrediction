import json
from pathlib import Path

import pytest

from epp.cli import main

TOKEN = "supersecret-test-token"  # noqa: S105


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
