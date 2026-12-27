import argparse
import importlib.util
from collections.abc import Callable
from datetime import UTC, datetime
from typing import cast

import pytest
from helpers import REPO_ROOT


def _load_run_time() -> Callable[[str], datetime]:
    path = REPO_ROOT / "ml-python" / "scripts" / "record_fixtures.py"
    spec = importlib.util.spec_from_file_location("record_fixtures", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return cast("Callable[[str], datetime]", module._run_time)


def test_naive_run_time_means_utc() -> None:
    assert _load_run_time()("2025-10-25T12:00") == datetime(2025, 10, 25, 12, tzinfo=UTC)


def test_utc_offset_is_accepted() -> None:
    assert _load_run_time()("2025-10-25T12:00+00:00") == datetime(2025, 10, 25, 12, tzinfo=UTC)


def test_other_offset_is_rejected() -> None:
    with pytest.raises(argparse.ArgumentTypeError, match="offset"):
        _load_run_time()("2025-10-25T12:00+02:00")
