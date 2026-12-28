from pathlib import Path

import pytest
from pydantic import SecretStr, ValidationError

from epp.config import Settings, get_settings


def test_defaults() -> None:
    settings = get_settings()
    assert settings.log_level == "INFO"
    assert settings.log_dir == Path("logs")
    assert settings.log_max_bytes == 5_000_000
    assert settings.log_backup_count == 5
    assert settings.data_dir == Path("data")
    assert settings.ddnn_device == "cpu"
    assert settings.pretrained_device == "cpu"


def test_env_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EPP_LOG_LEVEL", "DEBUG")
    assert get_settings().log_level == "DEBUG"


def test_the_ddnn_device_is_cpu_or_cuda(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EPP_DDNN_DEVICE", "cuda")
    assert get_settings().ddnn_device == "cuda"
    monkeypatch.setenv("EPP_DDNN_DEVICE", "tpu")
    with pytest.raises(ValidationError):
        get_settings()


def test_the_pretrained_device_is_cpu_or_cuda_and_is_not_the_ddnn_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("EPP_PRETRAINED_DEVICE", "cuda")
    assert get_settings().pretrained_device == "cuda"
    assert get_settings().ddnn_device == "cpu"
    monkeypatch.setenv("EPP_PRETRAINED_DEVICE", "tpu")
    with pytest.raises(ValidationError):
        get_settings()


def test_the_forecast_is_local_unless_set(monkeypatch: pytest.MonkeyPatch) -> None:
    assert get_settings().forecast_on == ("local",)
    assert get_settings().forecast_ssh_host is None
    monkeypatch.setenv("EPP_FORECAST_ON", "desktop")
    monkeypatch.setenv("EPP_FORECAST_SSH_HOST", "user@desktop")
    assert get_settings().forecast_on == ("desktop",)
    assert get_settings().forecast_ssh_host == "user@desktop"
    monkeypatch.setenv("EPP_FORECAST_ON", "colab, desktop")
    assert get_settings().forecast_on == ("colab", "desktop")
    for wrong in ("cloud", "colab,cloud", ""):
        monkeypatch.setenv("EPP_FORECAST_ON", wrong)
        with pytest.raises(ValidationError):
            get_settings()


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
        # Assigning to a frozen setting is the point of the test.
        settings.log_level = "DEBUG"  # ty: ignore[invalid-assignment]


def test_database_url_is_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    url = "postgresql://epp:db-password-xyz@127.0.0.1:55432/epp"
    assert get_settings().database_url is None
    monkeypatch.setenv("EPP_DATABASE_URL", url)
    settings = Settings()
    assert isinstance(settings.database_url, SecretStr)
    assert settings.database_url.get_secret_value() == url
    assert "db-password-xyz" not in repr(settings)
    assert "db-password-xyz" not in str(settings.model_dump(mode="json"))
