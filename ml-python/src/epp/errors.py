"""Base exceptions shared across the package."""


class EppError(Exception):
    """Base class for errors the CLI reports and turns into a non-zero exit code."""


class DatabaseConnectionError(EppError):
    """The database could not be reached. The message never contains the URL."""


class StoreError(EppError):
    """A database operation failed. The connection is open, so the message holds no URL."""


class WeightsLoadError(EppError):
    """The weights of a pretrained model could not be downloaded, read or loaded."""


class RemoteForecastError(EppError):
    """A model could not run on the other machine. The message never has the inputs."""


class MissingSettingError(EppError):
    """A setting the command needs is not set."""

    def __init__(self, env_name: str) -> None:
        super().__init__(f"{env_name} is not set")
