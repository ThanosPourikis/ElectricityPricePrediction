"""The holdout guard of the backtest."""

from datetime import date
from pathlib import Path
from typing import cast

import pandas as pd
import pytest

from epp.backtest.run import HoldoutError, _model_tables, _pairs, run_backtest
from epp.backtest.walk_forward import WalkForwardResult
from epp.store.observations import Connection


def test_a_window_that_reaches_into_the_holdout_is_refused(tmp_path: Path) -> None:
    with pytest.raises(HoldoutError, match="holdout stays unseen until Phase 4"):
        run_backtest(cast("Connection", None), date(2026, 6, 1), date(2026, 7, 2), tmp_path)
    assert not list(tmp_path.iterdir())


def test_the_report_has_penalties_for_ridge_and_inputs_kept_for_lear() -> None:
    day, later = date(2025, 10, 6), date(2025, 10, 13)
    empty = pd.DataFrame()
    runs = {
        "ridge": WalkForwardResult(
            empty, [], [(date(2025, 9, 29), 10.0), (day, 1.0)], [(day, 150)], []
        ),
        # The block before the window does not count.
        "lear": WalkForwardResult(
            empty,
            [later],
            [],
            [(day, 400)],
            [(date(2025, 9, 29), 1.0), (day, 40.0), (later, 43.0)],
        ),
    }
    text = "\n\n".join(_model_tables(day, runs))
    assert "## Penalties" in text
    assert "| ridge | 1 | 1 |" in text
    assert "| ridge | 10 |" not in text
    assert "## Inputs kept" in text
    assert "| lear | 41.5 |" in text
    assert "| lear | 1 |" in text  # one fallback day of lear, none of ridge
    assert "| ridge | 0 |" in text
    assert "| lear | 400 | 400 |" in text


def test_every_model_that_learns_is_tested_against_ridge() -> None:
    models = ["yesterday", "epf_naive", "ridge", "ridge_full", "lear"]
    assert _pairs(models, ["ridge", "ridge_full", "lear"]) == [
        ("yesterday", "epf_naive"),
        ("ridge", "epf_naive"),
        ("ridge_full", "epf_naive"),
        ("lear", "epf_naive"),
        ("ridge_full", "ridge"),
        ("lear", "ridge"),
    ]
