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
            empty, [], [(date(2025, 9, 29), 10.0), (day, 1.0)], [(day, 150)], [], [], []
        ),
        # The block before the window does not count.
        "lear": WalkForwardResult(
            empty,
            [later],
            [],
            [(day, 400)],
            [(date(2025, 9, 29), 1.0), (day, 40.0), (later, 43.0)],
            [],
            [],
        ),
        # The block before the window does not count.
        "xgboost": WalkForwardResult(
            empty,
            [],
            [],
            [(day, 300)],
            [],
            [(date(2025, 9, 29), 9), (day, 120), (later, 2000)],
            [],
        ),
        # The block before the window does not count.
        "ddnn": WalkForwardResult(
            empty,
            [],
            [],
            [(day, 400)],
            [],
            [],
            [(date(2025, 9, 29), 5.0), (day, 100.0), (later, 200.0)],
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
    assert "## Trees" in text
    assert "| xgboost | 120 | 1060 | 2000 |" in text
    assert "| lear | 120" not in text
    assert "## Epochs" in text
    assert "| ddnn | 100.0 | 150.0 | 200.0 |" in text
    assert "| xgboost | 100.0" not in text


def test_every_learner_is_tested_against_ridge_and_a_tree_or_ddnn_model_against_lear() -> None:
    models = ["yesterday", "epf_naive", "ridge", "lear", "xgboost", "lightgbm_full", "ddnn"]
    learned = ["ridge", "lear", "xgboost", "lightgbm_full", "ddnn"]
    assert _pairs(models, learned) == [
        ("yesterday", "epf_naive"),
        ("ridge", "epf_naive"),
        ("lear", "epf_naive"),
        ("xgboost", "epf_naive"),
        ("lightgbm_full", "epf_naive"),
        ("ddnn", "epf_naive"),
        ("lear", "ridge"),
        ("xgboost", "ridge"),
        ("lightgbm_full", "ridge"),
        ("ddnn", "ridge"),
        ("xgboost", "lear"),
        ("lightgbm_full", "lear"),
        ("ddnn", "lear"),
    ]


def test_a_tree_model_is_not_tested_against_lear_when_lear_is_not_in_the_run() -> None:
    assert _pairs(["ridge", "xgboost"], ["ridge", "xgboost"]) == [
        ("ridge", "epf_naive"),
        ("xgboost", "epf_naive"),
        ("xgboost", "ridge"),
    ]
