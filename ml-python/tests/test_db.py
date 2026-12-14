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
