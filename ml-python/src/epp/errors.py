"""Base exceptions shared by the ingest and store packages."""


class EppError(Exception):
    """Base class for errors the CLI reports and turns into a non-zero exit code."""


class MissingSettingError(EppError):
    """A setting the command needs is not set."""

    def __init__(self, env_name: str) -> None:
        super().__init__(f"{env_name} is not set")
        self.env_name = env_name
