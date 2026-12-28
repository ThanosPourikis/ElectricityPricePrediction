"""The two pretrained models on another machine: the transports, the checks and the worker."""

import ast
import base64
import hashlib
import io
import json
import re
import signal
from pathlib import Path

import numpy as np
import pytest
from fake_remote import ANSWER, install

from epp.errors import MissingSettingError, RemoteForecastError
from epp.models import chronos, remote, tabpfn, worker

STEPS = 4
KNOWN = np.ones((STEPS, 2), dtype=np.float32)
META: worker.TabpfnMeta = {
    "model": "tabpfn",
    "repo": "repo",
    "revision": "revision",
    "files": ["file"],
    "quantiles": [0.1, 0.5, 0.9],
    "sha256": "0",
    "seed": 0,
}


def _ask(on: remote.Target = "desktop") -> np.ndarray:
    return remote.Remote(on, "user@desktop").quantiles(META, {"known": KNOWN}, (3, STEPS))


def test_the_desktop_gets_the_request_on_stdin_and_no_command(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    arguments = tmp_path / "arguments"
    record = f"import pathlib, sys\npathlib.Path({str(arguments)!r}).write_text(repr(sys.argv[1:]))"
    install(monkeypatch, tmp_path, "ssh", f"{record}\n{ANSWER}")
    target = remote.Remote("desktop", "user@desktop")
    found = target.quantiles(META, {"known": KNOWN}, (3, STEPS))
    assert found.tolist() == [[10.0] * STEPS, [20.0] * STEPS, [30.0] * STEPS]
    assert target.gpu == "Fake GPU"
    assert ast.literal_eval(arguments.read_text()) == [
        "-T",
        "-o",
        "BatchMode=yes",
        "-o",
        "ConnectTimeout=10",
        "--",
        "user@desktop",
    ]


def test_colab_gets_one_script_with_the_locked_versions_that_is_deleted(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    copy, arguments = tmp_path / "script.py", tmp_path / "arguments"
    fake = (
        "import json, pathlib, shutil, sys\n"
        f"pathlib.Path({str(arguments)!r}).write_text(json.dumps(sys.argv[1:]))\n"
        f"shutil.copy(sys.argv[-1], {str(copy)!r})\n"
        'print(\'EPP-RESULT {"gpu": "T4", "quantiles": [[1,1,1,1],[2,2,2,2],[3,3,3,3]]}\')\n'
    )
    install(monkeypatch, tmp_path, "colab", fake)
    assert _ask("colab")[1].tolist() == [2.0] * STEPS
    passed = json.loads(arguments.read_text())
    assert passed[:-1] == ["run", "--gpu", "T4", "--timeout", "600"]
    assert not Path(passed[-1]).exists()
    script = copy.read_text()
    ast.parse(script, feature_version=(3, 12))
    assert re.search(r'"chronos-forecasting==[\d.]+", "tabpfn==[\d.]+"', script)
    embedded = re.findall(r'b64decode\("([^"]+)"\)', script)
    assert base64.b64decode(embedded[0]).decode() == Path(worker.__file__).read_text()
    with np.load(io.BytesIO(base64.b64decode(embedded[1])), allow_pickle=False) as request:
        assert json.loads(str(request["meta"])) == META


def test_the_worker_runs_on_the_python_of_colab() -> None:
    ast.parse(Path(worker.__file__).read_text(), feature_version=(3, 12))


@pytest.mark.parametrize("on", ["desktop", "colab"])
def test_a_failed_command_reports_its_status_and_last_lines_only(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, on: remote.Target
) -> None:
    fake = (
        "import sys\n"
        "for n in range(100):\n"
        "    print(f'line {n}')\n"
        "print('x' * 10_000, file=sys.stderr)\n"
        "sys.exit(3)\n"
    )
    install(monkeypatch, tmp_path, "ssh" if on == "desktop" else "colab", fake)
    with pytest.raises(RemoteForecastError, match="exit status 3") as error:
        _ask(on)
    message = str(error.value)
    assert "line 99" in message
    assert "line 50" not in message
    assert max(map(len, message.splitlines())) == remote.TAIL_WIDTH


def test_a_call_that_does_not_end_is_stopped(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, request: pytest.FixtureRequest
) -> None:
    stopped = tmp_path / "stopped"
    # A test run started in the background ignores interrupts, and the call would inherit that.
    before = signal.signal(signal.SIGINT, signal.default_int_handler)
    request.addfinalizer(lambda: signal.signal(signal.SIGINT, before))
    # A shell: it starts at once on a busy machine, unlike Python.
    ssh = tmp_path / "ssh"
    ssh.write_text(
        f"#!/bin/sh\ntrap 'touch {stopped}; exit' INT\nsleep 60 >/dev/null 2>&1 &\nwait\n"
    )
    ssh.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path), prepend=":")
    monkeypatch.setattr(remote, "CALL_TIMEOUT", 2)
    with pytest.raises(RemoteForecastError, match="did not finish"):
        _ask()
    # Interrupted, not killed, so that `colab run` can release its machine.
    assert stopped.exists()


def _result(quantiles: str, gpu: str = "T4") -> str:
    return f'print(\'EPP-RESULT {{"gpu": "{gpu}", "quantiles": {quantiles}}}\')\n'


@pytest.mark.parametrize(
    ("fake", "problem"),
    [
        ("print('hello')\n", "no result"),
        ("print('EPP-RESULT {')\n", "not valid"),
        (_result("[[1,1,1,1],[2,2,2,2],[3,3,3,3]]", gpu=""), "not valid"),
        (_result("[[1,1,1,1],[2,2,2,2]]"), "not shaped"),
        (_result("[[1,1,1,1],[2,2,2],[3,3,3,3]]"), "not shaped"),
        (_result("[[1,1,1,1],[2,NaN,2,2],[3,3,3,3]]"), "not a finite number"),
    ],
)
def test_an_answer_that_is_not_a_forecast_is_refused(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, fake: str, problem: str
) -> None:
    install(monkeypatch, tmp_path, "ssh", fake)
    with pytest.raises(RemoteForecastError, match=problem):
        _ask()


def test_a_missing_command_is_a_remote_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(RemoteForecastError, match="cannot run colab"):
        _ask("colab")


def test_the_desktop_needs_a_host() -> None:
    with pytest.raises(MissingSettingError, match="EPP_FORECAST_SSH_HOST"):
        remote.Remote("desktop", None)


# The packages of the worker, replaced: the models answer as the fakes of the other tests do.
_FAKES = {
    "torch.py": """\
float32 = "float32"


class Tensor:
    # scipy looks it up in any imported torch.
    pass


class cuda:
    @staticmethod
    def is_available():
        return True

    @staticmethod
    def get_device_name(_):
        return "Fake GPU"
""",
    "huggingface_hub.py": """\
def hf_hub_download(repo, name, *, revision, token):
    return __file__
""",
    "chronos.py": """\
from fake_chronos import FakePipeline


class Chronos2Pipeline:
    @staticmethod
    def from_pretrained(path, **kwargs):
        assert kwargs["device_map"] == "cuda"
        return FakePipeline()
""",
    "tabpfn/__init__.py": """\
from fake_tabpfn import FakeRegressor


class TabPFNRegressor:
    @staticmethod
    def create_default_for_version(version, *, model_path, device, random_state):
        assert device == "cuda"
        regressor = FakeRegressor()
        regressor.model_path = model_path
        return regressor
""",
    "tabpfn/constants.py": """\
class ModelVersion:
    V2 = "v2"
""",
}


def test_the_worker_gives_what_the_local_models_give(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from fake_chronos import FakePipeline  # noqa: PLC0415
    from fake_tabpfn import FakeRegressor  # noqa: PLC0415

    for name, source in _FAKES.items():
        (tmp_path / name).parent.mkdir(exist_ok=True)
        (tmp_path / name).write_text(source)
    path = f"{tmp_path}:{Path(__file__).parent}"
    ssh = (
        "import os, sys\n"
        f"os.environ['PYTHONPATH'] = {path!r}\n"
        f"os.execv(sys.executable, [sys.executable, '-P', {worker.__file__!r}])\n"
    )
    install(monkeypatch, tmp_path, "ssh", ssh)
    # The "weights" the fake hub downloads is its own file.
    weights = (tmp_path / "huggingface_hub.py").read_bytes()
    monkeypatch.setattr(tabpfn, "WEIGHTS_SHA256", hashlib.sha256(weights).hexdigest())
    target = remote.Remote("desktop", "desktop")
    rng = np.random.default_rng(0)
    past, known = rng.normal(size=(20, 2)), rng.normal(size=(STEPS, 2))
    price = rng.normal(size=20)
    for found, expected in (
        (
            chronos.forecast_day(target.load_pipeline(), past, price, known, ["a", "b"]),
            chronos.forecast_day(FakePipeline(), past, price, known, ["a", "b"]),
        ),
        (
            tabpfn.forecast_day(target.load_regressor(), past, price, known),
            tabpfn.forecast_day(FakeRegressor(), past, price, known),
        ),
    ):
        np.testing.assert_array_equal(found, expected)
    assert target.gpu == "Fake GPU"
    monkeypatch.setattr(tabpfn, "WEIGHTS_SHA256", "0")
    with pytest.raises(RemoteForecastError, match="not the pinned weights"):
        tabpfn.forecast_day(target.load_regressor(), past, price, known)
