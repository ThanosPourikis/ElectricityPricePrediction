from pathlib import Path

import pytest
from pydantic import SecretStr, ValidationError

from epp.config import Settings, get_settings

TOKEN = "supersecret-test-token"  # noqa: S105


def test_defaults() -> None:
    settings = get_settings()
    assert settings.log_level == "INFO"
    assert settings.log_dir == Path("logs")
    assert settings.log_max_bytes == 5_000_000
    assert settings.log_backup_count == 5
    assert settings.entsoe_api_token is None


def test_env_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EPP_LOG_LEVEL", "DEBUG")
    assert get_settings().log_level == "DEBUG"


def test_invalid_level_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EPP_LOG_LEVEL", "LOUD")
    with pytest.raises(ValidationError):
        get_settings()


def test_env_file_is_read(isolated_env: Path) -> None:
    (isolated_env / ".env").write_text("EPP_LOG_LEVEL=ERROR\n", encoding="utf-8")
    assert get_settings().log_level == "ERROR"


def test_settings_are_frozen() -> None:
    settings = get_settings()
    with pytest.raises(ValidationError):
        settings.log_level = "DEBUG"  # type: ignore[misc]


def test_token_is_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EPP_ENTSOE_API_TOKEN", TOKEN)
    settings = Settings()
    assert isinstance(settings.entsoe_api_token, SecretStr)
    assert settings.entsoe_api_token.get_secret_value() == TOKEN
    assert TOKEN not in str(settings)
    assert TOKEN not in repr(settings)
    assert TOKEN not in str(settings.model_dump(mode="json"))


def test_database_url_is_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    url = "postgresql://epp:db-password-xyz@127.0.0.1:55432/epp"
    assert get_settings().database_url is None
    monkeypatch.setenv("EPP_DATABASE_URL", url)
    settings = Settings()
    assert isinstance(settings.database_url, SecretStr)
    assert settings.database_url.get_secret_value() == url
    assert "db-password-xyz" not in repr(settings)
    assert "db-password-xyz" not in str(settings.model_dump(mode="json"))
