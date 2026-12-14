"""Application settings, read from the environment and an optional ``.env`` file."""

from pathlib import Path
from typing import Literal

from pydantic import NonNegativeInt, PositiveInt, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings. Environment variables use the ``EPP_`` prefix."""

    model_config = SettingsConfigDict(
        env_prefix="EPP_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        frozen=True,
    )

    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    log_dir: Path = Path("logs")
    log_max_bytes: PositiveInt = 5_000_000
    log_backup_count: NonNegativeInt = 5
    data_dir: Path = Path("data")
    database_url: SecretStr | None = None


def get_settings() -> Settings:
    """Load settings from the current environment."""
    return Settings()
