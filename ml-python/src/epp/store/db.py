"""Database connection."""

from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

import psycopg
from psycopg.rows import TupleRow

from epp.config import Settings
from epp.errors import DatabaseConnectionError, MissingSettingError, StoreError


def _password(path: Path) -> str:
    """Return the password in ``path``. No error holds any of its content."""
    try:
        text = path.read_text(encoding="utf-8").strip()
    except OSError as exc:
        msg = f"cannot read EPP_DATABASE_PASSWORD_FILE ({path}): {exc.strerror}"
        raise DatabaseConnectionError(msg) from None
    except UnicodeDecodeError:
        # Not chained: the message of a decode error quotes the bytes.
        msg = f"EPP_DATABASE_PASSWORD_FILE ({path}) is not a text file"
        raise DatabaseConnectionError(msg) from None
    if not text or not text.isprintable():
        msg = f"EPP_DATABASE_PASSWORD_FILE ({path}) is empty or not a line of text"
        raise DatabaseConnectionError(msg)
    return text


def connect(settings: Settings) -> psycopg.Connection[TupleRow]:
    """Open an autocommit connection to ``settings.database_url``. The URL is never logged.

    Autocommit makes each ``conn.transaction()`` block a real transaction, so every written
    chunk or model run is committed on its own and a later failure does not roll it back.
    """
    if settings.database_url is None:
        raise MissingSettingError("EPP_DATABASE_URL")
    password = None
    if settings.database_password_file is not None:
        password = _password(settings.database_password_file)
    try:
        return psycopg.connect(
            settings.database_url.get_secret_value(), autocommit=True, password=password
        )
    except psycopg.Error:
        # Not chained: psycopg and libpq messages can repeat parts of the URL, password included.
        msg = (
            "could not connect to the database in EPP_DATABASE_URL; check the URL (use letters "
            "and digits only in the password) and that the database is running"
        )
        raise DatabaseConnectionError(msg) from None


@contextmanager
def consistent_read(conn: psycopg.Connection[TupleRow]) -> Generator[None]:
    """Run the block in one read-only transaction that sees a single state of the database.

    Repeatable read: every query sees what was committed before the first one, so a job that
    writes meanwhile cannot mix states. ``conn`` must not be in a transaction already.
    """
    try:
        with conn.transaction():
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            yield
    except psycopg.Error as exc:
        msg = f"the read transaction failed: {type(exc).__name__}: {exc}"
        raise StoreError(msg) from exc
