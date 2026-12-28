"""Run one call of Chronos-2 or TabPFN-2 on a machine with a GPU, for ``epp.models.remote``.

Standalone: it imports nothing from ``epp``, only numpy, torch, chronos, tabpfn and the hub, and
runs on Python 3.12 (Colab is older than this project). It reads one request from stdin, an
``.npz`` file with the arrays of the call and ``meta`` (the pinned weights and settings as JSON),
and prints one line, ``EPP-RESULT {"gpu": ..., "quantiles": ...}``. It runs only on a GPU.

Run it with ``python -P``: without it its folder is on the path, and ``chronos`` and ``tabpfn``
would be the modules of ``epp`` of the same names.
"""

import hashlib
import io
import json
import os
import sys
from pathlib import Path
from typing import Final, TypedDict

import numpy as np
import numpy.typing as npt

MARK: Final = "EPP-RESULT "


class ChronosMeta(TypedDict):
    """The weights and the settings of a Chronos-2 call."""

    model: str
    repo: str
    revision: str
    files: list[str]
    quantiles: list[float]
    context_length: int
    names: list[str]


class TabpfnMeta(TypedDict):
    """The weights and the settings of a TabPFN-2 call."""

    model: str
    repo: str
    revision: str
    files: list[str]
    quantiles: list[float]
    sha256: str
    seed: int


def _weights(repo: str, revision: str, files: list[str]) -> list[Path]:
    """Return the files of the pinned commit, downloaded if the cache does not have them."""
    from huggingface_hub import hf_hub_download

    return [Path(hf_hub_download(repo, name, revision=revision, token=False)) for name in files]


def _chronos(meta: ChronosMeta, arrays: dict[str, npt.NDArray[np.float32]]) -> npt.NDArray:
    """Return the quantiles of the day, shaped (steps, quantiles)."""
    import torch
    from chronos import Chronos2Pipeline

    snapshot = _weights(meta["repo"], meta["revision"], meta["files"])[0].parent
    pipeline = Chronos2Pipeline.from_pretrained(
        snapshot, local_files_only=True, device_map="cuda", dtype=torch.float32
    )
    names = meta["names"]
    steps = len(arrays["known"])
    item = {
        "target": arrays["target"],
        "past_covariates": {name: arrays["past"][:, k] for k, name in enumerate(names)},
        "future_covariates": {name: arrays["known"][:, k] for k, name in enumerate(names)},
    }
    quantiles, _ = pipeline.predict_quantiles(
        [item],
        prediction_length=steps,
        quantile_levels=meta["quantiles"],
        context_length=meta["context_length"],
    )
    return np.asarray(quantiles[0], dtype=np.float64).reshape(steps, len(meta["quantiles"]))


def _tabpfn(meta: TabpfnMeta, arrays: dict[str, npt.NDArray[np.float32]]) -> npt.NDArray:
    """Return the quantiles of the day, shaped (quantiles, rows)."""
    from tabpfn import TabPFNRegressor
    from tabpfn.constants import ModelVersion

    path = _weights(meta["repo"], meta["revision"], meta["files"])[0]
    if hashlib.sha256(path.read_bytes()).hexdigest() != meta["sha256"]:
        sys.exit(f"{path} is not the pinned weights")
    regressor = TabPFNRegressor.create_default_for_version(
        ModelVersion.V2, model_path=str(path), device="cuda", random_state=meta["seed"]
    )
    if Path(str(getattr(regressor, "model_path", ""))) != path:
        sys.exit(f"the package would not load {path}")
    regressor.fit(arrays["context"], arrays["price"])
    found = regressor.predict(arrays["known"], output_type="quantiles", quantiles=meta["quantiles"])
    return np.asarray(found, dtype=np.float64)


def main() -> None:
    """Answer the request on stdin."""
    # Before the packages are imported, which read them once: no telemetry, no browser login.
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    os.environ["TABPFN_DISABLE_TELEMETRY"] = "1"
    os.environ["TABPFN_NO_BROWSER"] = "1"
    import torch

    if not torch.cuda.is_available():
        sys.exit("torch sees no GPU")
    with np.load(io.BytesIO(sys.stdin.buffer.read()), allow_pickle=False) as request:
        arrays = {name: request[name] for name in request.files}
    meta = json.loads(str(arrays.pop("meta")))
    run = _chronos if meta["model"] == "chronos" else _tabpfn
    found = run(meta, arrays)
    result = {"gpu": torch.cuda.get_device_name(0), "quantiles": found.tolist()}
    print("\n" + MARK + json.dumps(result), flush=True)


if __name__ == "__main__":
    main()
