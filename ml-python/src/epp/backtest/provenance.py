"""What a backtest run records so it can be traced and repeated: the code, the data and the cost.

The code is the git commit (and whether the working tree differs from it) and the hash of
``uv.lock``. The data is a hash of the inputs the run read, the baselines and the actual prices,
read at one cut-off. A run that cannot be traced to a commit is not recorded: ``git_state`` raises.
No secret and no database URL goes into any of it.
"""

import hashlib
import resource
import subprocess
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Final

import pandas as pd

from epp.config import get_settings
from epp.errors import EppError
from epp.models import Spec, chronos, ddnn, tabpfn, trees
from epp.models.average import AverageSpec
from epp.models.chronos import ChronosSpec
from epp.models.ddnn import DdnnSpec
from epp.models.lear import LearSpec
from epp.models.ridge import RidgeSpec
from epp.models.tabpfn import TabpfnSpec

PACKAGE_DIR: Final = Path(__file__).resolve().parent
# ml-python/src/epp/backtest -> ml-python
LOCK_FILE: Final = PACKAGE_DIR.parents[2] / "uv.lock"
GIT_TIMEOUT_SECONDS: Final = 30
# ``ru_maxrss`` is in kilobytes on Linux.
KILOBYTES_PER_MEGABYTE: Final = 1024
SHORT_HASH: Final = 12


class ProvenanceError(EppError):
    """The run cannot be traced to its code, so it is not recorded."""


@dataclass(frozen=True)
class GitState:
    """The commit of the code and whether the working tree has changes (untracked files too)."""

    sha: str
    dirty: bool


def _git(arguments: list[str], cwd: Path) -> str:
    """Run git with a fixed argument list and return its output."""
    try:
        done = subprocess.run(  # noqa: S603
            ["git", *arguments],  # noqa: S607
            cwd=cwd,
            capture_output=True,
            text=True,
            check=True,
            timeout=GIT_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        detail = exc.stderr.strip() if isinstance(exc, subprocess.CalledProcessError) else str(exc)
        msg = f"cannot read the git state of {cwd} (git {' '.join(arguments)}): {detail}"
        raise ProvenanceError(msg) from exc
    return done.stdout.strip()


def git_state(cwd: Path = PACKAGE_DIR) -> GitState:
    """Return the commit and the dirty flag of the repository that contains ``cwd``.

    An install without a repository sets both ``EPP_GIT_SHA`` and ``EPP_GIT_DIRTY``, which are then
    returned. One without the other is an error.
    """
    settings = get_settings()
    if settings.git_sha is not None and settings.git_dirty is not None:
        return GitState(settings.git_sha, settings.git_dirty)
    if settings.git_sha is not None or settings.git_dirty is not None:
        msg = "set both EPP_GIT_SHA and EPP_GIT_DIRTY, or neither"
        raise ProvenanceError(msg)
    sha = _git(["rev-parse", "HEAD"], cwd)
    dirty = bool(_git(["status", "--porcelain"], cwd))
    return GitState(sha, dirty)


def lock_sha256(lock: Path | None = None) -> str:
    """Return the SHA-256 of ``lock``, by default ``EPP_LOCK_FILE`` or the source tree's."""
    lock = lock or get_settings().lock_file or LOCK_FILE
    try:
        return hashlib.sha256(lock.read_bytes()).hexdigest()
    except OSError as exc:
        msg = f"cannot read the lock file {lock}: {exc}"
        raise ProvenanceError(msg) from exc


def data_sha256(frames: Mapping[str, pd.DataFrame | pd.Series]) -> str:
    """Return a stable hash of named frames and series.

    The same values give the same hash; the order of the columns does not matter, the order of the
    rows does, and one changed value gives another hash. A series is hashed with its index.
    """
    digest = hashlib.sha256()
    for name in sorted(frames):
        item = frames[name]
        frame = item.rename_axis("index").reset_index() if isinstance(item, pd.Series) else item
        digest.update(f"{name}:{len(frame)}:".encode())
        for column in sorted(frame.columns, key=str):
            values = pd.util.hash_pandas_object(frame[column], index=False)
            digest.update(f"{column}:{frame[column].dtype}:".encode())
            digest.update(values.to_numpy().tobytes())
    return digest.hexdigest()


def peak_memory_mb() -> float:
    """Return the peak resident memory of this process so far, in MB."""
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / KILOBYTES_PER_MEGABYTE


def model_config(spec: Spec) -> dict[str, object]:  # noqa: PLR0911
    """Return the spec of a learned model as a dict: its kind and every setting.

    A tree model has the fixed settings of its library too, and the seed is one of them. A DDNN has
    its fixed settings, its seeds and the device it trains on. Chronos-2 has its weights (name and
    commit), its context length and the device it runs on. TabPFN-2 has its weights (name, commit
    and checksum), its context and the device. An average has the names of its members, whose own
    configs are recorded with them.
    """
    if isinstance(spec, AverageSpec):
        return {"kind": "average", "members": list(spec.members)}
    if isinstance(spec, RidgeSpec):
        return {"kind": "ridge", **asdict(spec)}
    if isinstance(spec, LearSpec):
        return {"kind": "lear", **asdict(spec)}
    if isinstance(spec, DdnnSpec):
        return {"kind": "ddnn", **asdict(spec), "settings": ddnn.settings()}
    if isinstance(spec, ChronosSpec):
        return {"kind": "chronos", **asdict(spec), "settings": chronos.settings()}
    if isinstance(spec, TabpfnSpec):
        return {"kind": "tabpfn", **asdict(spec), "settings": tabpfn.settings()}
    return {"kind": "trees", **asdict(spec), "settings": trees.settings(spec)}
