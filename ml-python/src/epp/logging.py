"""Logging setup: human console output plus a rotating JSON log file."""

import json
import logging
import logging.handlers
import sys
from datetime import UTC, datetime
from typing import Any, Final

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


class RedactingFilter(logging.Filter):
    """Replace the plain value of known secrets in messages and string extras."""

    def __init__(self, secrets: tuple[str, ...]) -> None:
        super().__init__()
        self._secrets = tuple(s for s in secrets if s)

    def _redact(self, text: str) -> str:
        for secret in self._secrets:
            text = text.replace(secret, MASK)
        return text

    def filter(self, record: logging.LogRecord) -> bool:
        if not self._secrets:
            return True
        record.msg = self._redact(record.getMessage())
        record.args = None
        # Exception text often carries secrets (for example a request URL with a token),
        # so render it here, redact it, and let formatters use the cached text.
        if record.exc_info:
            record.exc_text = self._redact(logging.Formatter().formatException(record.exc_info))
            record.exc_info = None
        elif record.exc_text:
            record.exc_text = self._redact(record.exc_text)
        if record.stack_info:
            record.stack_info = self._redact(record.stack_info)
        for key, value in list(record.__dict__.items()):
            if key not in _STANDARD_ATTRS and isinstance(value, str):
                record.__dict__[key] = self._redact(value)
        return True


class JsonFormatter(logging.Formatter):
    """Format each record as one JSON object per line."""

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
        return json.dumps(payload, ensure_ascii=False)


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
    return tuple(values)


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

    redactor = RedactingFilter(_secret_values(settings))

    console = logging.StreamHandler(sys.stderr)
    console.setFormatter(logging.Formatter(CONSOLE_FORMAT))

    settings.log_dir.mkdir(parents=True, exist_ok=True)
    file_handler = logging.handlers.RotatingFileHandler(
        settings.log_dir / LOG_FILE_NAME,
        maxBytes=settings.log_max_bytes,
        backupCount=settings.log_backup_count,
        encoding="utf-8",
    )
    file_handler.setFormatter(JsonFormatter())

    for handler in (console, file_handler):
        handler.addFilter(redactor)
        setattr(handler, _HANDLER_MARK, True)
        root.addHandler(handler)
