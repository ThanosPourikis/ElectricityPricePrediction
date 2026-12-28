"""The backup scripts of deploy/backup against a disposable, migrated Postgres."""

import hashlib
import os
import shutil
import subprocess
import time
from pathlib import Path

import psycopg
import pytest
from conftest import REPO_ROOT, Database
from psycopg.rows import TupleRow

pytestmark = pytest.mark.integration


def _run(script: str, **env: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603
        [str(REPO_ROOT / "deploy" / "backup" / script)],
        env={**os.environ, **env},
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )


@pytest.fixture
def source(database: Database, conn: psycopg.Connection[TupleRow]) -> Database:
    """The disposable database with a few observations."""
    conn.execute(
        """
        INSERT INTO observation
        SELECT 'henex.day_ahead_price', t, t, extract(hour FROM t), 60, t, t
        FROM generate_series('2026-01-01'::timestamptz, '2026-01-03', '1 hour') AS t
        """
    )
    return database


def _backup(source: Database, folder: Path, **env: str) -> subprocess.CompletedProcess[str]:
    return _run(
        "backup.sh",
        EPP_BACKUP_CONTAINER=source.container,
        EPP_BACKUP_DIR=str(folder),
        **env,
    )


def _only(folder: Path, pattern: str) -> Path:
    (found,) = folder.glob(pattern)
    return found


def test_a_backup_restores_to_what_was_recorded(source: Database, tmp_path: Path) -> None:
    assert _backup(source, tmp_path).returncode == 0
    dump = _only(tmp_path, "*.dump")
    manifest = _only(tmp_path, "*.manifest")
    assert {path.stat().st_mode & 0o777 for path in (dump, manifest)} == {0o600}
    assert sorted(tmp_path.iterdir()) == sorted([dump, manifest])

    result = _run("restore-check.sh", EPP_BACKUP_DIR=str(tmp_path))
    assert result.returncode == 0, result.stderr
    assert "rows public.observation 49\n" in result.stdout

    # A record that does not match the data is reported.
    text = manifest.read_text()
    manifest.write_text(text.replace("rows public.observation 49", "rows public.observation 50"))
    result = _run("restore-check.sh", EPP_BACKUP_DIR=str(tmp_path))
    assert result.returncode != 0
    assert "differs from the record" in result.stderr


def test_a_damaged_dump_fails(source: Database, tmp_path: Path) -> None:
    assert _backup(source, tmp_path).returncode == 0
    dump = _only(tmp_path, "*.dump")
    manifest = _only(tmp_path, "*.manifest")
    cut = dump.read_bytes()[: dump.stat().st_size // 2]
    dump.write_bytes(cut)
    result = _run("restore-check.sh", FILE=str(dump))
    assert result.returncode != 0
    assert "checksum mismatch" in result.stderr

    # Even with a checksum that fits the truncated file, the restore fails.
    lines = manifest.read_text().splitlines()
    lines[0] = f"sha256 {hashlib.sha256(cut).hexdigest()}"
    manifest.write_text("\n".join(lines) + "\n")
    result = _run("restore-check.sh", FILE=str(dump))
    assert result.returncode != 0
    assert "pg_restore failed" in result.stderr


def test_a_failed_dump_leaves_no_file(source: Database, tmp_path: Path) -> None:
    # A docker whose pg_dump writes part of a dump and then fails.
    fake = tmp_path / "bin" / "docker"
    fake.parent.mkdir()
    fake.write_text(
        "#!/bin/sh\n"
        'case "$*" in *" pg_dump "*) echo PGDMP; exit 1 ;; esac\n'
        f'exec {shutil.which("docker")} "$@"\n'
    )
    fake.chmod(0o755)
    folder = tmp_path / "backups"
    result = _backup(source, folder, PATH=f"{fake.parent}{os.pathsep}{os.environ['PATH']}")
    assert result.returncode != 0
    assert list(folder.iterdir()) == []


def test_only_the_newest_backups_are_kept(source: Database, tmp_path: Path) -> None:
    others = [tmp_path / name for name in ("notes.manifest", "epp-old.dump", "epp.dump")]
    for other in others:
        other.write_text("not a backup of ours")
    written = []
    for _ in range(3):
        result = _backup(source, tmp_path, EPP_BACKUP_KEEP="2")
        assert result.returncode == 0, result.stderr
        written.append(Path(result.stdout.split()[0]))
        time.sleep(1.1)  # the name has the second
    assert [path.exists() for path in written] == [False, True, True]
    assert len(list(tmp_path.glob("epp-2*"))) == 4
    assert all(other.exists() for other in others)
