import json
import logging
import logging.handlers
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from epp.config import Settings, get_settings
from epp.logging import MASK, configure_logging

TOKEN = "supersecret-test-token"  # noqa: S105


def _lines(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8").splitlines()


def test_file_created_in_configured_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("EPP_LOG_DIR", str(tmp_path / "nested" / "logs"))
    configure_logging(get_settings())
    logging.getLogger("t").info("hello")
    assert (tmp_path / "nested" / "logs" / "epp.log").is_file()


def test_lines_are_json_with_utc_timestamp(isolated_env: Path) -> None:
    configure_logging(get_settings())
    logging.getLogger("my.logger").info("hello %s", "world", extra={"answer": 42, "obj": object()})
    record = json.loads(_lines(isolated_env / "logs" / "epp.log")[-1])
    assert record["level"] == "INFO"
    assert record["logger"] == "my.logger"
    assert record["message"] == "hello world"
    assert record["answer"] == 42
    assert isinstance(record["obj"], str)
    ts = datetime.fromisoformat(record["ts"])
    assert ts.utcoffset() == timedelta(0)


def test_idempotent() -> None:
    settings = get_settings()
    before = list(logging.getLogger().handlers)
    configure_logging(settings)
    configure_logging(settings)
    added = [h for h in logging.getLogger().handlers if h not in before]
    files = [h for h in added if isinstance(h, logging.handlers.RotatingFileHandler)]
    consoles = [h for h in added if not isinstance(h, logging.handlers.RotatingFileHandler)]
    assert len(files) == 1
    assert len(consoles) == 1


def test_root_level_from_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EPP_LOG_LEVEL", "WARNING")
    configure_logging(get_settings())
    assert logging.getLogger().level == logging.WARNING


def test_rotation(monkeypatch: pytest.MonkeyPatch, isolated_env: Path) -> None:
    monkeypatch.setenv("EPP_LOG_MAX_BYTES", "300")
    monkeypatch.setenv("EPP_LOG_BACKUP_COUNT", "2")
    configure_logging(get_settings())
    logger = logging.getLogger("rotation")
    for i in range(100):
        logger.info("message number %d with some padding", i)
    names = sorted(p.name for p in (isolated_env / "logs").iterdir())
    assert names == ["epp.log", "epp.log.1", "epp.log.2"]


def test_exception_info_serialised(isolated_env: Path) -> None:
    configure_logging(get_settings())
    try:
        raise ValueError("boom")  # noqa: TRY301
    except ValueError:
        logging.getLogger("exc").exception("failed")
    record = json.loads(_lines(isolated_env / "logs" / "epp.log")[-1])
    assert "ValueError: boom" in record["exc_info"]


def test_secrets_are_redacted(
    monkeypatch: pytest.MonkeyPatch, isolated_env: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("EPP_ENTSOE_API_TOKEN", TOKEN)
    settings = Settings()
    assert settings.entsoe_api_token is not None
    configure_logging(settings)
    logger = logging.getLogger("redaction")
    logger.info("token is %s", settings.entsoe_api_token.get_secret_value())
    logger.info("leaky extra", extra={"header": f"Bearer {TOKEN}"})
    logger.info("settings %s", settings.model_dump(mode="json"))
    log_text = (isolated_env / "logs" / "epp.log").read_text(encoding="utf-8")
    stderr = capsys.readouterr().err
    assert TOKEN not in log_text
    assert TOKEN not in stderr
    assert MASK in log_text
    assert MASK in stderr


def test_secrets_in_exceptions_are_redacted(
    monkeypatch: pytest.MonkeyPatch, isolated_env: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("EPP_ENTSOE_API_TOKEN", TOKEN)
    configure_logging(get_settings())
    message = f"GET https://example.invalid/api?securityToken={TOKEN} failed"
    try:
        raise ConnectionError(message)  # noqa: TRY301
    except ConnectionError:
        logging.getLogger("exc").exception("request failed")
    record = json.loads(_lines(isolated_env / "logs" / "epp.log")[-1])
    stderr = capsys.readouterr().err
    assert "ConnectionError" in record["exc_info"]
    assert MASK in record["exc_info"]
    assert TOKEN not in record["exc_info"]
    assert TOKEN not in stderr
    assert "ConnectionError" in stderr


def test_secrets_in_structured_extras_are_redacted(
    monkeypatch: pytest.MonkeyPatch, isolated_env: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("EPP_ENTSOE_API_TOKEN", TOKEN)
    configure_logging(get_settings())
    logging.getLogger("t").info("request", extra={"params": {"securityToken": TOKEN}})
    text = (isolated_env / "logs" / "epp.log").read_text(encoding="utf-8")
    assert TOKEN not in text
    assert json.loads(text.splitlines()[-1])["params"]["securityToken"] == MASK
    assert TOKEN not in capsys.readouterr().err


def test_secrets_that_json_escapes_are_redacted(
    monkeypatch: pytest.MonkeyPatch, isolated_env: Path
) -> None:
    token = 'tok"en\\with-escapes'  # noqa: S105
    monkeypatch.setenv("EPP_ENTSOE_API_TOKEN", token)
    configure_logging(get_settings())
    logging.getLogger("t").info("token %s", token, extra={"header": token})
    record = json.loads(_lines(isolated_env / "logs" / "epp.log")[-1])
    assert record["message"] == f"token {MASK}"
    assert record["header"] == MASK


def test_database_url_is_redacted(
    monkeypatch: pytest.MonkeyPatch, isolated_env: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    url = "postgresql://epp:db-password-xyz@127.0.0.1:55432/epp"
    monkeypatch.setenv("EPP_DATABASE_URL", url)
    settings = Settings()
    configure_logging(settings)
    logging.getLogger("t").info("connecting to %s", url)
    logging.getLogger("t").info("settings %s", settings.model_dump(mode="json"))
    log_text = (isolated_env / "logs" / "epp.log").read_text(encoding="utf-8")
    assert url not in log_text
    assert url not in capsys.readouterr().err
    assert MASK in log_text
