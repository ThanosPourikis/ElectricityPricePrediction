"""The holdout guard of the backtest."""

from datetime import date
from pathlib import Path
from typing import cast

import pandas as pd
import pytest

from epp.backtest.run import HoldoutError, _model_tables, _pairs, _pretrained, run_backtest
from epp.backtest.walk_forward import WalkForwardResult
from epp.models import tabpfn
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


def test_a_model_that_is_not_trained_has_no_training_days_row_and_a_fallback_row() -> None:
    day = date(2025, 10, 6)
    runs = {
        "ridge": WalkForwardResult(pd.DataFrame(), [], [(day, 1.0)], [(day, 150)], [], [], []),
        "chronos": WalkForwardResult(pd.DataFrame(), [day], [], [], [], [], []),
    }
    text = "\n\n".join(_model_tables(day, runs))
    assert "| ridge | 150 | 150 |" in text
    assert "| chronos | 1 |" in text
    assert "| chronos | " not in text.split("## Training days")[1]
    only = "\n\n".join(_model_tables(day, {"chronos": runs["chronos"]}))
    assert "## Training days" not in only
    assert "| chronos | 1 |" in only


def test_the_report_says_which_weights_chronos_uses_and_which_days_they_cannot_have_seen() -> None:
    text = _pretrained(["chronos"])
    assert text.startswith("## Pretrained models")
    assert (
        "amazon/chronos-2 at commit 95a9710e2596287d08352589f42634fa5abdf0a7 (Apache-2.0)" in text
    )
    assert "8064 quarter-hours (84 days)" in text
    assert "published on 2025-10-30" in text
    assert "days from 2025-11-01 on are certain to be unseen" in text
    assert '"from 2025-11-01"' in text
    assert "float32, on cpu" in text


def test_the_report_says_which_weights_tabpfn_uses_and_what_the_model_card_does_not_say() -> None:
    text = _pretrained(["chronos", "tabpfn", "tabpfn_full"])
    assert "chronos is not trained here" in text
    assert "tabpfn, tabpfn_full are not trained here" in text
    assert "Prior-Labs/TabPFN-v2-reg (TabPFN version 2) at commit " + tabpfn.REVISION in text
    assert "file tabpfn-v2-regressor.ckpt with sha256 " + tabpfn.WEIGHTS_SHA256 in text
    assert "Prior Labs License 1.1" in text
    assert "published on 2025-01-05 and the model card does not state the data" in text
    assert "at most 10000 rows" in text
    assert "refitted every 7 days" in text
    assert "amazon/chronos-2 at commit" in text
    assert "days from 2025-11-01 on are certain to be unseen" in text
    assert "tabpfn" not in _pretrained(["chronos"])


def test_every_learner_is_tested_against_ridge_and_the_other_families_against_lear() -> None:
    models = [
        "yesterday",
        "epf_naive",
        "ridge",
        "lear",
        "xgboost",
        "lightgbm_full",
        "ddnn",
        "chronos",
    ]
    learned = ["ridge", "lear", "xgboost", "lightgbm_full", "ddnn", "chronos"]
    assert _pairs(models, learned) == [
        ("yesterday", "epf_naive"),
        ("ridge", "epf_naive"),
        ("lear", "epf_naive"),
        ("xgboost", "epf_naive"),
        ("lightgbm_full", "epf_naive"),
        ("ddnn", "epf_naive"),
        ("chronos", "epf_naive"),
        ("lear", "ridge"),
        ("xgboost", "ridge"),
        ("lightgbm_full", "ridge"),
        ("ddnn", "ridge"),
        ("chronos", "ridge"),
        ("xgboost", "lear"),
        ("lightgbm_full", "lear"),
        ("ddnn", "lear"),
        ("chronos", "lear"),
    ]


def test_an_average_is_tested_against_each_of_its_members_after_the_other_pairs() -> None:
    models = ["epf_naive", "ridge", "chronos", "tabpfn", "average"]
    learned = ["ridge", "chronos", "tabpfn", "average"]
    pairs = _pairs(models, learned)
    assert pairs[-2:] == [("average", "chronos"), ("average", "tabpfn")]
    assert ("average", "ridge") in pairs
    assert ("average", "epf_naive") in pairs


def test_a_tree_model_is_not_tested_against_lear_when_lear_is_not_in_the_run() -> None:
    assert _pairs(["ridge", "xgboost"], ["ridge", "xgboost"]) == [
        ("ridge", "epf_naive"),
        ("xgboost", "epf_naive"),
        ("xgboost", "ridge"),
    ]
