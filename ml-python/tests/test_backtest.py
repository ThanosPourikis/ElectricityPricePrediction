"""The holdout guard of the backtest."""

from datetime import date
from pathlib import Path
from typing import cast

import pytest

from epp.backtest.run import HoldoutError, run_backtest
from epp.store.observations import Connection


def test_a_window_that_reaches_into_the_holdout_is_refused(tmp_path: Path) -> None:
    with pytest.raises(HoldoutError, match="holdout stays unseen until Phase 4"):
        run_backtest(cast("Connection", None), date(2026, 6, 1), date(2026, 7, 2), tmp_path)
    assert not list(tmp_path.iterdir())
