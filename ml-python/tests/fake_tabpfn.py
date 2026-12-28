"""A small stand-in for the TabPFN-2 regressor, for unit tests: it needs no weights and no torch.

It keeps every call, and its forecast depends on every input (the mean of the context prices, the
mean of each context column and the sum of the inputs of each row), so a test that changes any
input sees the forecast change. A missing value (NaN) counts as 0. Its three quantiles come out in
the wrong order on purpose, so the sorting is exercised.
"""

from dataclasses import dataclass

import numpy as np
import numpy.typing as npt

Floats = npt.NDArray[np.float64]


@dataclass(frozen=True)
class Call:
    """One ``fit`` and the ``predict`` that followed it."""

    context: Floats
    price: Floats
    known: Floats
    output_type: str
    quantiles: list[float]


class FakeRegressor:
    """Records its calls and returns ``[median + 1, median, median - 1]`` for every row."""

    def __init__(self) -> None:
        self.calls: list[Call] = []
        self._fitted: tuple[Floats, Floats] | None = None

    def fit(self, x: npt.NDArray[np.float32], y: npt.NDArray[np.float32]) -> FakeRegressor:
        """Take the context."""
        self._fitted = (np.array(x, dtype=np.float64), np.array(y, dtype=np.float64))
        return self

    def predict(
        self, x: npt.NDArray[np.float32], *, output_type: str, quantiles: list[float]
    ) -> list[Floats]:
        """Return one array per quantile, each with a value per row of ``x``."""
        assert self._fitted is not None
        context, price = self._fitted
        known = np.array(x, dtype=np.float64)
        self.calls.append(Call(context, price, known, output_type, list(quantiles)))
        base = np.nan_to_num(price).mean() + np.nan_to_num(context).mean(axis=0).sum()
        median = base + np.nan_to_num(known).sum(axis=1)
        return [median + 1.0, median, median - 1.0]
