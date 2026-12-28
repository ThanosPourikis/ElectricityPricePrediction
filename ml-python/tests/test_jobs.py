import os
import subprocess
import sys
from datetime import date

import pytest

from epp.jobs import forecast
from epp.models.ddnn import device_memory_errors


def test_only_the_models_that_need_no_fit_are_supported() -> None:
    assert forecast.MODELS == ("chronos", "tabpfn", "tabpfn_full", "average", "average_full")
    with pytest.raises(forecast.UnsupportedModelError, match="cannot forecast with 'ridge'"):
        # No connection: the name is refused before it is used.
        forecast.run_forecast(None, date(2025, 10, 25), "ridge")  # ty: ignore[invalid-argument-type]


def test_the_out_of_memory_errors_of_torch_and_tabpfn_become_an_epp_error() -> None:
    # In a process of its own: an import of the real tabpfn stays in ``sys.modules``.
    code = (
        "import torch\n"
        "from tabpfn.errors import TabPFNCUDAOutOfMemoryError\n"
        "from epp.models.ddnn import DeviceMemoryError, device_memory_errors\n"
        "for error in (torch.OutOfMemoryError(), TabPFNCUDAOutOfMemoryError()):\n"
        "    try:\n"
        "        with device_memory_errors('a model'):\n"
        "            raise error\n"
        "    except DeviceMemoryError:\n"
        "        continue\n"
        "    raise SystemExit(1)\n"
    )
    env = {**os.environ, "TABPFN_DISABLE_TELEMETRY": "1"}
    subprocess.run([sys.executable, "-c", code], check=True, env=env)  # noqa: S603 (our own code)


def test_other_errors_of_a_model_pass_unchanged() -> None:
    def broken() -> None:
        with device_memory_errors("a model"):
            msg = "a bug"
            raise RuntimeError(msg)

    with pytest.raises(RuntimeError, match="a bug"):
        broken()
