"""What a run records: the data hash, the git state, the lock hash, the model configs."""

import hashlib
import json
import os
import subprocess
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from epp.backtest.provenance import (
    GitState,
    ProvenanceError,
    data_sha256,
    git_state,
    lock_sha256,
    model_config,
    peak_memory_mb,
)
from epp.models import SPECS, ridge


def _settings(config: dict[str, object]) -> dict[str, object]:
    """Return the fixed settings in a model config."""
    settings = config["settings"]
    assert isinstance(settings, dict)
    return {str(key): value for key, value in settings.items()}


def _frames() -> dict[str, pd.DataFrame | pd.Series]:
    ts = pd.date_range("2025-06-11", periods=4, freq="15min", tz="UTC")
    inputs = pd.DataFrame(
        {"ts_utc": ts, "a": [1.0, 2.0, np.nan, 4.0], "day": [ts[0].date()] * 4, "b": list("wxyz")}
    )
    actual = pd.Series([10.0, 11.0, 12.0, 13.0], index=pd.Index(ts, name="ts_utc"))
    return {"inputs": inputs, "actual": actual}


def test_the_same_data_gives_the_same_hash() -> None:
    first, second = _frames(), _frames()
    assert data_sha256(first) == data_sha256(second)
    assert len(data_sha256(first)) == 64


def test_one_changed_value_gives_another_hash() -> None:
    reference = data_sha256(_frames())
    changed = _frames()
    changed["actual"].iloc[2] += 1e-9
    assert data_sha256(changed) != reference
    missing = _frames()
    inputs = missing["inputs"]
    assert isinstance(inputs, pd.DataFrame)
    inputs.loc[0, "a"] = np.nan
    assert data_sha256(missing) != reference
    shorter = _frames()
    shorter["actual"] = shorter["actual"].iloc[:3]
    assert data_sha256(shorter) != reference


def test_the_hash_does_not_depend_on_the_column_order_but_on_the_row_order() -> None:
    reference = data_sha256(_frames())
    shuffled = _frames()
    inputs = shuffled["inputs"]
    assert isinstance(inputs, pd.DataFrame)
    shuffled["inputs"] = inputs[["b", "day", "a", "ts_utc"]]
    assert data_sha256(shuffled) == reference
    reordered = _frames()
    inputs = reordered["inputs"]
    assert isinstance(inputs, pd.DataFrame)
    reordered["inputs"] = inputs.iloc[::-1].reset_index(drop=True)
    assert data_sha256(reordered) != reference


def test_the_hash_depends_on_the_name_of_each_frame() -> None:
    frames = _frames()
    assert data_sha256({"x": frames["inputs"]}) != data_sha256({"y": frames["inputs"]})


def _git(repo: Path, *arguments: str) -> None:
    subprocess.run(  # noqa: S603
        ["git", "-c", "commit.gpgsign=false", *arguments],  # noqa: S607
        cwd=repo,
        check=True,
        capture_output=True,
        env={
            "PATH": os.environ["PATH"],
            "GIT_AUTHOR_NAME": "t",
            "GIT_AUTHOR_EMAIL": "t@example.invalid",
            "GIT_COMMITTER_NAME": "t",
            "GIT_COMMITTER_EMAIL": "t@example.invalid",
            "GIT_CONFIG_GLOBAL": "/dev/null",
        },
    )


def test_the_git_state_has_the_commit_and_the_dirty_flag(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    (repo / "a.txt").write_text("one", encoding="utf-8")
    _git(repo, "add", "a.txt")
    _git(repo, "commit", "-q", "-m", "one")
    clean = git_state(repo)
    assert len(clean.sha) == 40
    assert not clean.dirty
    (repo / "a.txt").write_text("two", encoding="utf-8")
    changed = git_state(repo)
    assert changed.dirty
    assert changed.sha == clean.sha
    _git(repo, "checkout", "-q", "--", "a.txt")
    (repo / "new.txt").write_text("untracked", encoding="utf-8")
    assert git_state(repo).dirty


def test_a_directory_outside_a_repository_is_a_clear_error(tmp_path: Path) -> None:
    with pytest.raises(ProvenanceError, match="cannot read the git state"):
        git_state(tmp_path)


def test_a_missing_git_is_a_clear_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(ProvenanceError, match="cannot read the git state"):
        git_state(tmp_path)


def test_the_lock_hash_is_the_sha256_of_the_file(tmp_path: Path) -> None:
    lock = tmp_path / "uv.lock"
    lock.write_bytes(b"locked")
    assert lock_sha256(lock) == hashlib.sha256(b"locked").hexdigest()
    with pytest.raises(ProvenanceError, match="lock file"):
        lock_sha256(tmp_path / "missing.lock")


def test_an_install_without_a_repository_names_its_commit_and_lock_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lock = tmp_path / "uv.lock"
    lock.write_bytes(b"locked")
    monkeypatch.setenv("EPP_LOCK_FILE", str(lock))
    assert lock_sha256() == hashlib.sha256(b"locked").hexdigest()
    monkeypatch.setenv("EPP_GIT_SHA", "a" * 40)
    monkeypatch.setenv("EPP_GIT_DIRTY", "false")
    # Outside a repository, so git is not asked.
    assert git_state(tmp_path) == GitState("a" * 40, dirty=False)


@pytest.mark.parametrize("name", ["EPP_GIT_SHA", "EPP_GIT_DIRTY"])
def test_half_of_a_recorded_git_state_is_an_error(
    name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(name, "a" * 40 if name == "EPP_GIT_SHA" else "true")
    with pytest.raises(ProvenanceError, match="both"):
        git_state()


def test_the_real_lock_file_and_this_repository_are_found() -> None:
    assert len(lock_sha256()) == 64
    assert len(git_state().sha) == 40


def test_the_model_config_has_the_kind_and_every_setting() -> None:
    assert model_config(SPECS["ridge_weather"]) == {
        "kind": "ridge",
        "groups": ("base", "weather"),
        "train_days": 365,
    }
    assert model_config(SPECS["lear_short"]) == {"kind": "lear", "train_days": 365}
    assert model_config(SPECS["ridge_long"])["train_days"] is None


def test_the_model_config_of_a_ddnn_has_its_kind_fixed_settings_seeds_and_device() -> None:
    config = model_config(SPECS["ddnn_long"])
    assert config["kind"] == "ddnn"
    assert config["train_days"] == 1460
    settings = _settings(config)
    assert settings["seeds"] == [0, 1, 2, 3]
    assert settings["members"] == 4
    assert settings["max_epochs"] == 1500
    assert settings["device"] in ("cpu", "cuda")
    json.dumps(config)


def test_the_model_config_of_chronos_has_the_weights_the_context_and_the_device() -> None:
    config = model_config(SPECS["chronos"])
    assert config["kind"] == "chronos"
    assert config["groups"] == ("base",)
    settings = _settings(config)
    assert settings["model"] == "amazon/chronos-2"
    assert settings["revision"] == "95a9710e2596287d08352589f42634fa5abdf0a7"
    assert settings["context_length"] == 8064
    assert settings["device"] == "cpu"
    json.dumps(config)


def test_the_model_config_of_tabpfn_has_the_weights_the_context_and_the_device() -> None:
    config = model_config(SPECS["tabpfn_full"])
    assert config["kind"] == "tabpfn"
    assert config["groups"] == ridge.SPECS["ridge_full"].groups
    settings = _settings(config)
    assert settings["model"] == "Prior-Labs/TabPFN-v2-reg"
    assert settings["revision"] == "02a44705ff7790b50cded404bc59adb94da456a1"
    assert str(settings["sha256"]).startswith("2ab5a07d")
    assert settings["context_days"] == 365
    assert settings["seed"] == 0
    assert settings["device"] == "cpu"
    json.dumps(config)


def test_the_model_config_of_an_average_has_its_kind_and_its_members() -> None:
    config = model_config(SPECS["average_full"])
    assert config == {"kind": "average", "members": ["chronos", "tabpfn_full"]}
    json.dumps(config)


def test_the_model_config_of_a_tree_model_has_its_kind_library_and_fixed_settings() -> None:
    config = model_config(SPECS["xgboost_henex"])
    assert config["kind"] == "trees"
    assert config["library"] == "xgboost"
    assert config["groups"] == ("base", "henex")
    assert config["train_days"] == 730
    trees = _settings(config)
    assert trees["objective"] == "reg:absoluteerror"
    assert trees["random_state"] == 0
    assert trees["max_trees"] == 2000
    assert trees["patience"] == 50
    other = model_config(SPECS["lightgbm"])
    assert (other["kind"], other["library"]) == ("trees", "lightgbm")
    other_trees = _settings(other)
    assert other_trees["objective"] == "l1"
    assert other_trees["deterministic"] is True
    assert other_trees["random_state"] == 0
    assert other_trees["n_jobs"] == 4
    json.dumps(config)
    json.dumps(other)


def test_the_peak_memory_is_positive() -> None:
    assert peak_memory_mb() > 1
