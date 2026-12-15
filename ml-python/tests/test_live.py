"""Live test: a real 3-day ingest of all three sources into a disposable Postgres."""

from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import psycopg
import pytest
from conftest import Database
from pydantic import SecretStr

from epp.config import Settings
from epp.ingest import pipeline
from epp.ingest.admie import CATEGORIES
from epp.ingest.henex import SERIES_IDS as HENEX_SERIES_IDS
from epp.ingest.openmeteo import SERIES_IDS, OpenMeteoClient
from epp.ingest.web import make_session
from epp.store.db import connect
from epp.timegrid import MARKET_TZ

pytestmark = pytest.mark.live


def test_last_three_days(database: Database, tmp_path: Path) -> None:
    # The window ends today (Brussels time), so every file in it has certainly been published.
    end: date = datetime.now(UTC).astimezone(MARKET_TZ).date()
    start = end - timedelta(days=3)
    conn: psycopg.Connection[tuple[Any, ...]]
    with connect(Settings(database_url=SecretStr(database.url))) as conn, make_session() as session:
        pipeline.ingest_henex(conn, session, start, end, tmp_path)
        pipeline.ingest_admie(conn, session, start, end)
        pipeline.ingest_openmeteo(conn, OpenMeteoClient(session), start, end)
        admie_series = [s for category in CATEGORIES.values() for s in category.series_ids]
        for series in (*HENEX_SERIES_IDS, *admie_series, *SERIES_IDS):
            row = conn.execute(
                "SELECT count(*) FROM observation WHERE series_id = %s", (series,)
            ).fetchone()
            assert row is not None
            assert row[0] > 0, series
