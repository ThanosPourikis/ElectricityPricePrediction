"""The database role of the scheduled jobs (DEC-052), on the real migrations."""

import subprocess
from collections.abc import Iterator
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pandas as pd
import psycopg
import pytest
from conftest import Database
from helpers import REPO_ROOT
from psycopg import sql
from pydantic import SecretStr

from epp.config import Settings
from epp.store.db import connect
from epp.store.forecasts import (
    ForecastRun,
    Score,
    read_forecasts,
    replace_forecast,
    upsert_scores,
)
from epp.store.observations import write_issued
from epp.timegrid import Point, issue_time

pytestmark = pytest.mark.integration

DAY = date(2025, 11, 12)
PASSWORD = "jobs-test-password"  # noqa: S105


@pytest.fixture
def jobs(database: Database, tmp_path: Path) -> Iterator[psycopg.Connection[tuple[Any, ...]]]:
    """A connection as the jobs make it: a URL without a password and the password in a file."""
    owner = Settings(database_url=SecretStr(database.url))
    with connect(owner) as conn:
        conn.execute("TRUNCATE observation, forecast_run CASCADE")
        conn.execute(sql.SQL("ALTER ROLE epp_jobs LOGIN PASSWORD {}").format(sql.Literal(PASSWORD)))
    secret = tmp_path / "password"
    secret.write_text(f"{PASSWORD}\n")
    url = urlsplit(database.url)
    without = url._replace(netloc=f"epp_jobs@{url.hostname}:{url.port}").geturl()
    settings = Settings(database_url=SecretStr(without), database_password_file=secret)
    with connect(settings) as conn:
        yield conn


def test_the_jobs_role_does_what_the_jobs_do(jobs: psycopg.Connection[tuple[Any, ...]]) -> None:
    now = datetime.now(UTC)
    point = Point(issue_time(DAY), 1.0, 15)
    assert write_issued(jobs, "henex.day_ahead_price", [point], now, now) == 1
    run = ForecastRun(
        model="average_full",
        delivery_day=DAY,
        issue_time=issue_time(DAY),
        data_cutoff=now,
        fallback=False,
        git_sha="0" * 40,
        git_dirty=False,
        lock_sha256="0" * 64,
        config={},
    )
    values = _values(now)
    first = replace_forecast(jobs, run, values)
    upsert_scores(jobs, {first: Score(1.0, 2.0, 0.5, 0.1, 80.0)})
    upsert_scores(jobs, {first: Score(1.0, 2.0, 0.5, 0.1, 80.0)})
    # A rerun deletes the run and, by cascade, its forecast and score.
    replace_forecast(jobs, run, values)
    assert len(read_forecasts(jobs, DAY)) == 1


def _values(ts: datetime) -> pd.DataFrame:
    return pd.DataFrame({"ts_utc": [ts], "p10": [1.0], "p50": [2.0], "p90": [3.0]})


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE observation SET value = 0",
        "DELETE FROM observation",
        "TRUNCATE forecast_run CASCADE",
        "INSERT INTO series SELECT * FROM series",
        "CREATE TABLE mine (x int)",
        "CREATE TEMPORARY TABLE mine (x int)",
        "ALTER TABLE observation ADD COLUMN x int",
        "DROP TABLE forecast",
        "CREATE ROLE other",
    ],
)
def test_the_jobs_role_can_do_nothing_else(
    jobs: psycopg.Connection[tuple[Any, ...]], statement: str
) -> None:
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        jobs.execute(statement.encode())


def _set_password(database: Database, file: Path) -> subprocess.CompletedProcess[str]:
    """Run the script of `make jobs-role` against the test database."""
    command = [str(REPO_ROOT / "deploy" / "set-jobs-password.sh"), str(file)]
    command += ["docker", "exec", "-i", database.container]
    return subprocess.run(command, capture_output=True, text=True, check=False, timeout=60)  # noqa: S603


def test_the_password_is_set_without_reaching_the_server_log(
    database: Database, tmp_path: Path
) -> None:
    secret = "only-in-this-test-4f9c"  # noqa: S105
    file = tmp_path / "password"
    file.write_text(secret)
    owner = Settings(database_url=SecretStr(database.url))
    assert _set_password(database, file).returncode == 0
    url = urlsplit(database.url)
    netloc = f"epp_jobs:{secret}@{url.hostname}:{url.port}"
    with psycopg.connect(url._replace(netloc=netloc).geturl()) as conn:
        assert conn.execute("SELECT current_user").fetchone() == ("epp_jobs",)
    # A statement that fails is written to the server log.
    with connect(owner) as conn:
        conn.execute("ALTER DATABASE epp SET default_transaction_read_only = on")
    try:
        failed = _set_password(database, file)
    finally:
        with connect(owner) as conn:
            conn.execute("SET default_transaction_read_only = off")
            conn.execute("ALTER DATABASE epp RESET default_transaction_read_only")
    assert failed.returncode != 0
    logs = subprocess.run(  # noqa: S603
        ["docker", "logs", database.container],  # noqa: S607
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    assert 'ALTER USER "epp_jobs" PASSWORD ' + "'SCRAM-SHA-256" in logs.stderr + logs.stdout
    assert secret not in logs.stderr + logs.stdout
    assert secret not in failed.stderr + failed.stdout
