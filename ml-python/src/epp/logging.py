"""Logging setup: human console output plus a rotating JSON log file."""

import json
import logging
import logging.handlers
import sys
from datetime import UTC, datetime
from typing import Any, Final, override

from pydantic import SecretStr

from epp.config import Settings

MASK: Final = "**********"
LOG_FILE_NAME: Final = "epp.log"
CONSOLE_FORMAT: Final = "%(asctime)s %(levelname)s %(name)s: %(message)s"

# Attributes every LogRecord has; anything else on a record came from ``extra``.
_STANDARD_ATTRS: Final = frozenset(
    logging.LogRecord("", 0, "", 0, "", None, None).__dict__,
) | {"message", "asctime", "taskName"}

_HANDLER_MARK: Final = "_epp_handler"


def _redact(text: str, secrets: tuple[str, ...]) -> str:
    """Replace every occurrence of each secret in text with the mask."""
    for secret in secrets:
        text = text.replace(secret, MASK)
    return text


class ConsoleFormatter(logging.Formatter):
    """Human-readable lines with known secret values masked."""

    def __init__(self, secrets: tuple[str, ...]) -> None:
        super().__init__(CONSOLE_FORMAT)
        self._secrets = secrets

    @override
    def format(self, record: logging.LogRecord) -> str:
        return _redact(super().format(record), self._secrets)


class JsonFormatter(logging.Formatter):
    """Format each record as one JSON object per line, with known secret values masked."""

    def __init__(self, secrets: tuple[str, ...]) -> None:
        super().__init__()
        # json.dumps escapes quotes, backslashes and control characters, so also mask
        # each secret in its escaped form.
        escaped = (json.dumps(s, ensure_ascii=False)[1:-1] for s in secrets)
        self._secrets = tuple(dict.fromkeys((*secrets, *escaped)))

    @override
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        if record.exc_info and not record.exc_text:
            record.exc_text = self.formatException(record.exc_info)
        if record.exc_text:
            payload["exc_info"] = record.exc_text
        if record.stack_info:
            payload["stack_info"] = self.formatStack(record.stack_info)
        for key, value in record.__dict__.items():
            if key in _STANDARD_ATTRS or key in payload:
                continue
            payload[key] = _jsonable(value)
        return _redact(json.dumps(payload, ensure_ascii=False), self._secrets)


def _jsonable(value: object) -> object:
    try:
        json.dumps(value)
    except TypeError, ValueError:
        return str(value)
    return value


def _secret_values(settings: Settings) -> tuple[str, ...]:
    values: list[str] = []
    for name in type(settings).model_fields:
        field_value = getattr(settings, name)
        if isinstance(field_value, SecretStr):
            values.append(field_value.get_secret_value())
    return tuple(v for v in values if v)


def _remove_epp_handlers(root: logging.Logger) -> None:
    for handler in list(root.handlers):
        if getattr(handler, _HANDLER_MARK, False):
            root.removeHandler(handler)
            handler.close()


def configure_logging(settings: Settings) -> None:
    """Configure the root logger. Safe to call more than once."""
    root = logging.getLogger()
    _remove_epp_handlers(root)
    root.setLevel(settings.log_level)

    secrets = _secret_values(settings)

    console = logging.StreamHandler(sys.stderr)
    console.setFormatter(ConsoleFormatter(secrets))

    settings.log_dir.mkdir(parents=True, exist_ok=True)
    file_handler = logging.handlers.RotatingFileHandler(
        settings.log_dir / LOG_FILE_NAME,
        maxBytes=settings.log_max_bytes,
        backupCount=settings.log_backup_count,
        encoding="utf-8",
    )
    file_handler.setFormatter(JsonFormatter(secrets))

    for handler in (console, file_handler):
        setattr(handler, _HANDLER_MARK, True)
        root.addHandler(handler)
