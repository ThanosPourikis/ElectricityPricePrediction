import logging
import os
import re
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import psycopg
import pytest
from helpers import FORECAST_CATEGORIES, REPO_ROOT
from pydantic import SecretStr

from epp.config import Settings
from epp.ingest import admie
from epp.store.db import connect


@pytest.fixture(autouse=True)
def isolated_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[Path]:
    """Run each test in an empty temp dir with no EPP_* variables and clean root handlers."""
    for name in [key for key in os.environ if key.startswith("EPP_")]:
        monkeypatch.delenv(name)
    monkeypatch.chdir(tmp_path)
    root = logging.getLogger()
    before = list(root.handlers)
    level = root.level
    yield tmp_path
    for handler in list(root.handlers):
        if handler not in before:
            root.removeHandler(handler)
            handler.close()
    root.setLevel(level)


# The Docker-backed fixtures below are only built by tests that ask for them (marked
# integration or live). Their container images come from deploy/docker-compose.yml.
_COMPOSE = REPO_ROOT / "deploy" / "docker-compose.yml"
_DB_PASSWORD = "epp-test-password"  # noqa: S105
_PG_ALIAS = "db"


def _compose_image(prefix: str) -> str:
    match = re.search(
        rf"^\s+image:\s+({re.escape(prefix)}\S+)$", _COMPOSE.read_text(), re.MULTILINE
    )
    assert match is not None, f"no image starting with {prefix} in {_COMPOSE}"
    return match.group(1)


@dataclass(frozen=True)
class Database:
    """A disposable Postgres with the real migrations applied, and a way to run dbmate."""

    url: str
    dbmate: Callable[[str], int]


@pytest.fixture(scope="session")
def database() -> Iterator[Database]:
    """Start the pinned Postgres on a network and migrate it with the pinned dbmate image."""
    from testcontainers.core.container import DockerContainer  # noqa: PLC0415
    from testcontainers.core.network import Network  # noqa: PLC0415

    with Network() as network:
        postgres = (
            DockerContainer(_compose_image("postgres:"))
            .with_network(network)
            .with_network_aliases(_PG_ALIAS)
            .with_env("POSTGRES_USER", "epp")
            .with_env("POSTGRES_DB", "epp")
            .with_env("POSTGRES_PASSWORD", _DB_PASSWORD)
            .with_exposed_ports(5432)
        )
        with postgres:
            deadline = time.monotonic() + 60
            # TCP on 127.0.0.1 only answers once the real server is up, not during init.
            while postgres.exec("pg_isready -h 127.0.0.1 -U epp -d epp").exit_code != 0:
                assert time.monotonic() < deadline, "postgres did not become ready"
                time.sleep(0.5)

            def dbmate(command: str) -> int:
                runner = (
                    DockerContainer(_compose_image("ghcr.io/amacneil/dbmate:"))
                    .with_network(network)
                    .with_env(
                        "DATABASE_URL",
                        f"postgres://epp:{_DB_PASSWORD}@{_PG_ALIAS}:5432/epp?sslmode=disable",
                    )
                    .with_volume_mapping(REPO_ROOT / "db", "/db", "ro")
                    .with_command(f"--migrations-dir /db/migrations --no-dump-schema {command}")
                )
                with runner:
                    code = runner.wait()
                    if code != 0:
                        logging.getLogger("dbmate").error("%s", runner.get_logs())
                    return code

            assert dbmate("up") == 0
            host = postgres.get_container_host_ip()
            port = postgres.get_exposed_port(5432)
            yield Database(f"postgresql://epp:{_DB_PASSWORD}@{host}:{port}/epp", dbmate)


@pytest.fixture
def conn(database: Database) -> Iterator[psycopg.Connection[tuple[Any, ...]]]:
    """The production connection (autocommit) to the migrated database, observations emptied."""
    settings = Settings(database_url=SecretStr(database.url))
    with connect(settings) as connection:
        connection.execute("TRUNCATE observation")
        yield connection


@pytest.fixture
def forecasts_only(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ingest only the load and RES forecast categories, which the recorded listings cover."""
    forecasts = {name: admie.CATEGORIES[name] for name in FORECAST_CATEGORIES}
    monkeypatch.setattr(admie, "CATEGORIES", forecasts)


@pytest.fixture
def isp_series(
    conn: psycopg.Connection[tuple[Any, ...]],
) -> Iterator[None]:
    """Add the two ISP forecast series, which come with a later migration, for one test."""
    ids = ("admie.load_forecast_isp", "admie.res_forecast_isp")
    for series in ids:
        conn.execute(
            "INSERT INTO series (id, source, unit, description) VALUES (%s, 'admie', 'MW', 'ISP')",
            (series,),
        )
    yield
    conn.execute("TRUNCATE observation")
    conn.execute("DELETE FROM series WHERE id = ANY(%s)", (list(ids),))
