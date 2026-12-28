"""Database connection."""

from collections.abc import Generator
from contextlib import contextmanager
from typing import Any

import psycopg

from epp.config import Settings
from epp.errors import DatabaseConnectionError, MissingSettingError, StoreError


def connect(settings: Settings) -> psycopg.Connection[tuple[Any, ...]]:
    """Open an autocommit connection to ``settings.database_url``. The URL is never logged.

    Autocommit makes each ``conn.transaction()`` block a real transaction, so every written
    chunk or model run is committed on its own and a later failure does not roll it back.
    """
    if settings.database_url is None:
        raise MissingSettingError("EPP_DATABASE_URL")
    try:
        return psycopg.connect(settings.database_url.get_secret_value(), autocommit=True)
    except psycopg.Error:
        # Not chained: psycopg and libpq messages can repeat parts of the URL, password included.
        msg = (
            "could not connect to the database in EPP_DATABASE_URL; check the URL (use letters "
            "and digits only in the password) and that the database is running"
        )
        raise DatabaseConnectionError(msg) from None


@contextmanager
def consistent_read(conn: psycopg.Connection[tuple[Any, ...]]) -> Generator[None]:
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
