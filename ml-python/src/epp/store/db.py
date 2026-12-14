"""Database connection."""

from typing import Any

import psycopg

from epp.config import Settings
from epp.errors import DatabaseConnectionError, MissingSettingError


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
