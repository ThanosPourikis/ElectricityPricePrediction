"""The torch part of the DDNN: the network, its loss and the training of one member.

Only ``epp.models.ddnn`` imports this module, when a DDNN is fitted.
"""

import functools
import logging
import math
import os
from typing import Final, override

import numpy as np
import numpy.typing as npt
import torch
from torch import Tensor, nn

from epp.config import get_settings
from epp.models.ddnn import (
    BATCH,
    DROPOUT,
    GRAD_CLIP,
    HIDDEN,
    LAYERS,
    LEARNING_RATE,
    MAX_EPOCHS,
    PARAMETER_FLOOR,
    PARAMETERS,
    PATIENCE,
    THREADS,
    VALIDATION_SHARE,
    DeviceError,
    Floats,
    Network,
    TrainingDivergedError,
)
from epp.slots import SLOTS_PER_DAY

logger = logging.getLogger(__name__)

# Needed by the deterministic algorithms of torch on a GPU.
CUBLAS_CONFIG: Final = ":4096:8"
_HALF_LOG_TWO_PI: Final = 0.5 * math.log(2.0 * math.pi)

Bools = npt.NDArray[np.bool_]
Ints = npt.NDArray[np.int_]


@functools.cache
def select_device() -> str:
    """Return the device of ``EPP_DDNN_DEVICE`` (``cpu`` by default) and log it once.

    Raises ``DeviceError`` for ``cuda`` if torch sees no GPU, for example with the CPU build.
    """
    device = get_settings().ddnn_device
    if device == "cuda" and not torch.cuda.is_available():
        msg = "EPP_DDNN_DEVICE=cuda but torch sees no GPU: use the GPU build (make setup TORCH=gpu)"
        raise DeviceError(msg)
    logger.info("the DDNN trains on %s", device, extra={"device": device})
    return device


def _prepare() -> None:
    """Fix the thread count and ask for deterministic algorithms, so a rerun gives the same fit."""
    os.environ.setdefault("CUBLAS_WORKSPACE_CONFIG", CUBLAS_CONFIG)
    torch.set_num_threads(THREADS)
    torch.use_deterministic_algorithms(True)


class _Net(nn.Module):
    """Batch norm on the inputs, two softplus layers, and the parameters of every slot."""

    def __init__(self, width: int) -> None:
        super().__init__()
        layers: list[nn.Module] = [nn.BatchNorm1d(width)]
        for size in [width, *[HIDDEN] * (LAYERS - 1)]:
            layers += [nn.Linear(size, HIDDEN), nn.Softplus(), nn.Dropout(DROPOUT)]
        self.hidden = nn.Sequential(*layers)
        self.output = nn.Linear(HIDDEN, SLOTS_PER_DAY * PARAMETERS)
        # Start from the distribution with scale 1 and tail weight 1, in the transformed price.
        start = math.log(math.expm1(1.0 - PARAMETER_FLOOR))
        with torch.no_grad():
            self.output.bias.view(SLOTS_PER_DAY, PARAMETERS)[:, 1::2] = start

    @override
    def forward(self, x: Tensor) -> Tensor:
        """Return (rows, slots, 4): location, scale, skewness and tail weight."""
        raw = self.output(self.hidden(x)).view(-1, SLOTS_PER_DAY, PARAMETERS)
        floored = nn.functional.softplus(raw) + PARAMETER_FLOOR
        keep = torch.tensor([False, True, False, True], device=raw.device)
        return torch.where(keep, floored, raw)


def nll(params: Tensor, target: Tensor, known: Tensor) -> Tensor:
    """Return the mean over the known (day, slot) values of the negative log likelihood.

    ``params`` are those of ``_Net.forward``, in the transformed price, and ``target`` is the
    transformed price (anything where ``known`` is False).
    """
    location, scale, skewness, tail = params.unbind(-1)
    u = (target - location) / scale
    z = skewness + tail * torch.asinh(u)
    loss = (
        torch.log(scale)
        - torch.log(tail)
        + 0.5 * torch.log1p(u * u)
        + 0.5 * z * z
        + _HALF_LOG_TWO_PI
    )
    return (loss * known).sum() / known.sum()


def _check(loss: float, seed: int, epoch: int) -> None:
    if not math.isfinite(loss):
        msg = f"the loss of the DDNN member with seed {seed} is {loss} in epoch {epoch}"
        raise TrainingDivergedError(msg)


def train(x: Floats, y: Floats, known: Bools, seed: int) -> tuple[Network, int]:
    """Train one network on a day per row: inputs ``x``, transformed prices ``y`` and ``known``.

    A random ``VALIDATION_SHARE`` of the days (drawn with ``seed``) is not fitted, and ends the
    training ``PATIENCE`` epochs after its best loss. Returns the network with its best weights and
    the number of epochs it took to reach them.
    """
    _prepare()
    device = select_device()
    torch.manual_seed(seed)
    order = np.random.default_rng(seed).permutation(len(x))
    stop = round(VALIDATION_SHARE * len(x))
    check_rows, fit_rows = order[:stop], order[stop:]

    def tensors(rows: Ints) -> tuple[Tensor, Tensor, Tensor]:
        return (
            torch.as_tensor(x[rows], dtype=torch.float32, device=device),
            torch.as_tensor(y[rows], dtype=torch.float32, device=device),
            torch.as_tensor(known[rows], dtype=torch.float32, device=device),
        )

    fit_x, fit_y, fit_known = tensors(fit_rows)
    check_x, check_y, check_known = tensors(check_rows)
    net = _Net(x.shape[1]).to(device)
    optimiser = torch.optim.Adam(net.parameters(), lr=LEARNING_RATE)
    shuffle = torch.Generator().manual_seed(seed)
    best, best_epoch, best_state = math.inf, 0, {}
    for epoch in range(1, MAX_EPOCHS + 1):
        net.train()
        total = torch.zeros((), device=device)
        for rows in torch.split(torch.randperm(len(fit_rows), generator=shuffle).to(device), BATCH):
            if len(rows) < 2:  # noqa: PLR2004
                continue  # batch norm needs two rows
            loss = nll(net(fit_x[rows]), fit_y[rows], fit_known[rows])
            optimiser.zero_grad(set_to_none=True)
            torch.autograd.backward(loss)
            nn.utils.clip_grad_norm_(net.parameters(), GRAD_CLIP)
            optimiser.step()
            total += loss.detach()
        _check(float(total), seed, epoch)
        net.eval()
        with torch.no_grad():
            checked = float(nll(net(check_x), check_y, check_known))
        _check(checked, seed, epoch)
        if checked < best:
            best, best_epoch = checked, epoch
            best_state = {name: value.clone() for name, value in net.state_dict().items()}
        elif epoch - best_epoch >= PATIENCE:
            break
    net.load_state_dict(best_state)
    net.eval()

    def predict(inputs: Floats) -> Floats:
        with torch.no_grad():
            out = net(torch.as_tensor(inputs, dtype=torch.float32, device=device))
        return np.asarray(out.double().cpu().numpy(), dtype=np.float64)

    return predict, best_epoch
