"""Base exceptions shared by the ingest and store packages."""


class EppError(Exception):
    """Base class for errors the CLI reports and turns into a non-zero exit code."""


class DatabaseConnectionError(EppError):
    """The database could not be reached. The message never contains the URL."""


class MissingSettingError(EppError):
    """A setting the command needs is not set."""

    def __init__(self, env_name: str) -> None:
        super().__init__(f"{env_name} is not set")
        self.env_name = env_name
