"""Application settings, read from the environment and an optional ``.env`` file."""

from pathlib import Path
from typing import Literal

from pydantic import Field, NonNegativeInt, PositiveInt, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

# Where the two pretrained models run in the daily job: on this machine, on a desktop over SSH or
# on a Colab GPU.
ForecastOn = Literal["local", "desktop", "colab"]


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
    # A file that holds the password, for a database URL without one (a container secret).
    database_password_file: Path | None = None
    # The commit of the code and whether its tree had changes, for an install without a repository
    # (the jobs image records them at build time). Without them git is asked.
    git_sha: str | None = Field(default=None, pattern=r"^[0-9a-f]{40}$")
    git_dirty: bool | None = None
    # Where `epp daily` writes the export that the web server reads.
    export_dir: Path = Path("data/export")
    # Every export writes the actual prices too. Off by default: the HEnEx terms (DEC-056).
    export_with_actuals: bool = False
    # The DDNN is faster on the CPU than on the GPU (DEC-029); cuda needs the GPU build of torch.
    ddnn_device: Literal["cpu", "cuda"] = "cpu"
    # The pretrained models (Chronos-2, TabPFN-2) are much faster on the GPU, but the default keeps
    # a machine without one working.
    pretrained_device: Literal["cpu", "cuda"] = "cpu"
    # Only `epp daily` reads it and passes it as `epp forecast --on`, so no other command goes
    # remote by accident. If it fails there, the forecast is made on this machine.
    forecast_on: ForecastOn = "local"
    # The SSH destination of the desktop (user@host), for forecast_on = desktop.
    forecast_ssh_host: str | None = None


def get_settings() -> Settings:
    """Load settings from the current environment."""
    return Settings()
