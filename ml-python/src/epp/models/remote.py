"""Chronos-2 and TabPFN-2 on another machine with a GPU: a Colab T4, or a desktop over SSH.

``RemotePipeline`` and ``RemoteRegressor`` implement the Protocols of ``chronos`` and ``tabpfn``
by sending the arrays of one call to ``worker.py``, so the features, the context, the sorting and
the average are the code that runs locally. Each call is a process of its own, with a list of
arguments and a time limit. An error has the exit status and the last lines of output, cut short,
and never the inputs.
"""

import base64
import contextlib
import importlib.metadata
import io
import json
import signal
import subprocess
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Final, Literal

import numpy as np
import numpy.typing as npt
from pydantic import BaseModel, Field, ValidationError

from epp.errors import MissingSettingError, RemoteForecastError
from epp.models import chronos, tabpfn, worker

# Seconds for one call. A forecast makes two, which end within the step limit of the daily job.
CALL_TIMEOUT: Final = 420
# Seconds an interrupted call has to end on its own.
STOP_TIMEOUT: Final = 30
TAIL_LINES: Final = 15
TAIL_WIDTH: Final = 200

Floats = npt.NDArray[np.float64]
Target = Literal["desktop", "colab"]

# Runs in a Colab notebook kernel. The request is on the last lines, so a traceback of the kernel
# never prints it.
_SCRIPT: Final = """\
import base64
import subprocess
import sys


def run(command, data=None):
    done = subprocess.run(command, input=data, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    print(done.stdout.decode(errors="replace"), flush=True)
    if done.returncode:
        sys.exit(done.returncode)


run([sys.executable, "-m", "pip", "install", "-q", {packages}])
run(
    [sys.executable, "-P", "-c", base64.b64decode("{worker}").decode()],
    base64.b64decode("{request}"),
)
"""


class _Response(BaseModel):
    """What the worker prints."""

    gpu: str = Field(min_length=1)
    quantiles: list[list[float]]


def colab_script(request: bytes) -> str:
    """Return one Python file for Colab: it installs the locked models and runs the worker."""
    packages = ", ".join(
        f'"{name}=={importlib.metadata.version(name)}"'
        for name in (chronos.PACKAGE, tabpfn.PACKAGE)
    )
    code = base64.b64encode(Path(worker.__file__).read_bytes()).decode()
    return _SCRIPT.format(
        packages=packages, worker=code, request=base64.b64encode(request).decode()
    )


def _failure(message: str, stdout: bytes, stderr: bytes) -> RemoteForecastError:
    """Return the error with the last lines of the output, without results."""
    text = (stdout + b"\n" + stderr).decode(errors="replace")
    lines = [
        line[:TAIL_WIDTH]
        for line in text.splitlines()
        if line.strip() and not line.startswith(worker.MARK)
    ]
    return RemoteForecastError("\n".join([message, *lines[-TAIL_LINES:]]))


def _call(command: list[str], request: bytes | None) -> str:
    """Run ``command`` with ``request`` on stdin and return the payload of the result line."""
    name = command[0]
    stdin = subprocess.DEVNULL if request is None else subprocess.PIPE
    try:
        with subprocess.Popen(  # noqa: S603 (a list of fixed arguments and one setting)
            command, stdin=stdin, stdout=subprocess.PIPE, stderr=subprocess.PIPE
        ) as process:
            try:
                stdout, stderr = process.communicate(request, timeout=CALL_TIMEOUT)
            except subprocess.TimeoutExpired:
                # An interrupt first: `colab run` releases its machine on the way out.
                process.send_signal(signal.SIGINT)
                with contextlib.suppress(subprocess.TimeoutExpired):
                    process.communicate(timeout=STOP_TIMEOUT)
                msg = f"{name} did not finish in {CALL_TIMEOUT} s"
                raise RemoteForecastError(msg) from None
            finally:
                if process.poll() is None:
                    process.kill()
    except OSError as exc:
        msg = f"cannot run {name}: {exc}"
        raise RemoteForecastError(msg) from exc
    if process.returncode:
        msg = f"{name} failed with exit status {process.returncode}"
        raise _failure(msg, stdout, stderr)
    for line in reversed(stdout.decode(errors="replace").splitlines()):
        if line.startswith(worker.MARK):
            return line.removeprefix(worker.MARK)
    msg = f"{name} printed no result (exit status {process.returncode})"
    raise _failure(msg, stdout, stderr)


class Remote:
    """Where the two pretrained models run when it is not this machine."""

    def __init__(self, on: Target, ssh_host: str | None) -> None:
        """Raise ``MissingSettingError`` for the desktop without a host."""
        if on == "desktop" and not ssh_host:
            env_name = "EPP_FORECAST_SSH_HOST"
            raise MissingSettingError(env_name)
        self._on = on
        self._host = ssh_host or ""
        # The name of the GPU that answered, None before the first answer.
        self.gpu: str | None = None

    def load_pipeline(self) -> RemotePipeline:
        """Return Chronos-2 on the other machine."""
        return RemotePipeline(self)

    def load_regressor(self) -> RemoteRegressor:
        """Return TabPFN-2 on the other machine."""
        return RemoteRegressor(self)

    def quantiles(
        self,
        meta: worker.ChronosMeta | worker.TabpfnMeta,
        arrays: Mapping[str, npt.NDArray[np.float32]],
        shape: tuple[int, int],
    ) -> Floats:
        """Run one call and return its quantiles, checked to be finite and of ``shape``."""
        buffer = io.BytesIO()
        np.savez_compressed(buffer, allow_pickle=False, meta=np.array(json.dumps(meta)), **arrays)
        payload = self._send(buffer.getvalue())
        try:
            response = _Response.model_validate_json(payload)
        except ValidationError:
            msg = f"the result of the {self._on} is not valid"
            raise RemoteForecastError(msg) from None
        rows, columns = shape
        found = response.quantiles
        if len(found) != rows or any(len(row) != columns for row in found):
            msg = f"the result of the {self._on} is not shaped {shape}"
            raise RemoteForecastError(msg)
        values = np.asarray(found, dtype=np.float64)
        if not np.isfinite(values).all():
            msg = f"the result of the {self._on} is not a finite number"
            raise RemoteForecastError(msg)
        self.gpu = response.gpu
        return values

    def _send(self, request: bytes) -> str:
        if self._on == "desktop":
            # The desktop runs its forced command: no code and no command is sent.
            options = ["-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10"]
            return _call(["ssh", *options, "--", self._host], request)
        with tempfile.NamedTemporaryFile("w", suffix=".py", encoding="utf-8") as script:
            script.write(colab_script(request))
            script.flush()
            return _call(["colab", "run", "--gpu", "T4", "--timeout", "600", script.name], None)


class RemotePipeline:
    """A ``chronos.Pipeline`` whose calls run on the other machine."""

    def __init__(self, remote: Remote) -> None:
        self._remote = remote

    def predict_quantiles(
        self,
        inputs: list[chronos.Item],
        prediction_length: int,
        quantile_levels: list[float],
        context_length: int,
    ) -> tuple[list[Floats], None]:
        """Return the quantiles of the one input, shaped (1, steps, quantiles)."""
        (item,) = inputs
        names = list(item["future_covariates"])
        meta: worker.ChronosMeta = {
            "model": "chronos",
            "repo": chronos.MODEL,
            "revision": chronos.REVISION,
            "files": chronos.FILES,
            "quantiles": quantile_levels,
            "context_length": context_length,
            "names": names,
        }
        arrays = {
            "target": item["target"],
            "past": np.column_stack([item["past_covariates"][name] for name in names]),
            "known": np.column_stack([item["future_covariates"][name] for name in names]),
        }
        shape = (prediction_length, len(quantile_levels))
        return [self._remote.quantiles(meta, arrays, shape)[None]], None


class RemoteRegressor:
    """A ``tabpfn.Regressor`` whose calls run on the other machine."""

    def __init__(self, remote: Remote) -> None:
        self._remote = remote
        self._context: dict[str, npt.NDArray[np.float32]] = {}

    def fit(self, x: npt.NDArray[np.float32], y: npt.NDArray[np.float32]) -> RemoteRegressor:
        """Keep the context, which is sent with the call of ``predict``."""
        self._context = {"context": x, "price": y}
        return self

    def predict(
        self,
        x: npt.NDArray[np.float32],
        *,
        output_type: Literal["quantiles"],
        quantiles: list[float],
    ) -> Floats:
        """Return the quantiles of the rows of ``x``, shaped (quantiles, rows)."""
        assert output_type == "quantiles"  # noqa: S101 (the only type of the Protocol)
        meta: worker.TabpfnMeta = {
            "model": "tabpfn",
            "repo": tabpfn.MODEL,
            "revision": tabpfn.REVISION,
            "files": [tabpfn.WEIGHTS_FILE],
            "quantiles": quantiles,
            "sha256": tabpfn.WEIGHTS_SHA256,
            "seed": tabpfn.SEED,
        }
        arrays = {**self._context, "known": x}
        return self._remote.quantiles(meta, arrays, (len(quantiles), len(x)))
