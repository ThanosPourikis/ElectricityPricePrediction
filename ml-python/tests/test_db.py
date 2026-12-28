from pathlib import Path

import pytest
from pydantic import SecretStr

from epp.config import Settings
from epp.errors import DatabaseConnectionError, MissingSettingError
from epp.store.db import connect

SECRET = "pa%zzw0rd"  # noqa: S105


def test_unset_url_is_a_clear_error() -> None:
    with pytest.raises(MissingSettingError, match="EPP_DATABASE_URL"):
        connect(Settings())


@pytest.mark.parametrize(
    "url",
    [
        f"postgresql://epp:{SECRET}@127.0.0.1:1/epp",  # malformed percent-encoding
        "postgresql://epp:pa55w0rd@127.0.0.1:1/epp",  # well formed, nothing listens
    ],
)
def test_connection_errors_never_show_the_url(url: str, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level("DEBUG")
    with pytest.raises(DatabaseConnectionError) as excinfo:
        connect(Settings(database_url=SecretStr(url)))
    password = url.split(":")[2].split("@", maxsplit=1)[0]
    shown = f"{excinfo.value!s} {excinfo.value!r} {caplog.text}"
    assert password not in shown
    assert url not in shown
    assert "EPP_DATABASE_URL" in str(excinfo.value)
    assert excinfo.value.__cause__ is None
    assert excinfo.value.__suppress_context__


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (b"", "empty or not a line of text"),
        (b" \n", "empty or not a line of text"),
        (b"first-secret\nsecond", "empty or not a line of text"),
        (b"nul\x00-secret", "empty or not a line of text"),
        (b"\xff\xfesecret", "is not a text file"),
        (None, "cannot read"),
    ],
)
def test_a_bad_password_file_is_named_without_its_content(
    content: bytes | None, message: str, tmp_path: Path
) -> None:
    file = tmp_path / "password"
    if content is not None:
        file.write_bytes(content)
    url = SecretStr("postgresql://epp_jobs@127.0.0.1:1/epp")
    with pytest.raises(DatabaseConnectionError, match=message) as error:
        connect(Settings(database_url=url, database_password_file=file))
    assert "EPP_DATABASE_PASSWORD_FILE" in str(error.value)
    assert "secret" not in str(error.value)
    assert error.value.__cause__ is None
