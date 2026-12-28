"""Stand-ins for the ``ssh`` and ``colab`` commands of a remote forecast: scripts on ``PATH``."""

import sys
from pathlib import Path
from typing import Final

import pytest

# Answers a request on stdin as ``worker.py`` does, with constant quantiles of the right shape.
ANSWER: Final = """\
import io, json, sys
import numpy as np

with np.load(io.BytesIO(sys.stdin.buffer.read()), allow_pickle=False) as request:
    meta, rows = json.loads(str(request["meta"])), len(request["known"])
found = np.tile([10.0, 20.0, 30.0], (rows, 1))
if meta["model"] == "tabpfn":
    found = found.T
print("EPP-RESULT " + json.dumps({"gpu": "Fake GPU", "quantiles": found.tolist()}))
"""


def install(monkeypatch: pytest.MonkeyPatch, directory: Path, name: str, body: str) -> None:
    """Put a Python script called ``name`` first on ``PATH``."""
    script = directory / name
    script.write_text(f"#!{sys.executable}\n{body}", encoding="utf-8")
    script.chmod(0o755)
    monkeypatch.setenv("PATH", str(directory), prepend=":")
