"""Live tests: a real ingest of the last 7 full delivery days into a disposable Postgres."""

import os
from datetime import UTC, date, datetime, timedelta
from typing import Any

import psycopg
import pytest
from conftest import Database
from pydantic import SecretStr

from epp.config import Settings
from epp.ingest import pipeline
from epp.ingest.entsoe import QUERIES, EntsoeClient
from epp.ingest.openmeteo import SERIES_IDS, OpenMeteoClient
from epp.store.db import connect
from epp.timegrid import MARKET_TZ

pytestmark = pytest.mark.live

# Read at import time: the autouse fixture removes EPP_* variables from each test.
TOKEN = os.environ.get("EPP_ENTSOE_API_TOKEN")


@pytest.mark.skipif(not TOKEN, reason="EPP_ENTSOE_API_TOKEN is not set")
def test_last_seven_days(database: Database) -> None:
    now = datetime.now(UTC)
    end: date = now.astimezone(MARKET_TZ).date()
    start = end - timedelta(days=7)
    conn: psycopg.Connection[tuple[Any, ...]]
    with connect(Settings(database_url=SecretStr(database.url))) as conn:
        weather = OpenMeteoClient()
        entsoe = EntsoeClient(SecretStr(TOKEN or ""))
        try:
            pipeline.ingest_openmeteo(conn, weather, start, end)
            pipeline.ingest_entsoe(conn, entsoe, start, end)
        finally:
            weather.close()
            entsoe.close()
        for series in (*QUERIES, *SERIES_IDS):
            row = conn.execute(
                "SELECT count(*) FROM observation WHERE series_id = %s", (series,)
            ).fetchone()
            assert row is not None
            assert row[0] > 0, series
