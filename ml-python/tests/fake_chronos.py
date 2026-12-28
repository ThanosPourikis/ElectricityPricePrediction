"""A small stand-in for the Chronos-2 pipeline, for unit tests: it needs no weights and no torch.

It keeps every call, and its forecast depends on every input (the mean of the context prices, of
each past covariate and the known covariates of each step), so a test that changes any input sees
the forecast change. A missing value (NaN) counts as 0. Its three quantiles come out in the wrong
order on purpose, so the sorting is exercised.
"""

from dataclasses import dataclass

import numpy as np
import numpy.typing as npt

from epp.models.chronos import Item

Floats = npt.NDArray[np.float64]


@dataclass(frozen=True)
class Call:
    """One call of ``predict_quantiles``."""

    target: Floats
    past: dict[str, Floats]
    known: dict[str, Floats]
    steps: int
    quantile_levels: list[float]
    context_length: int


class FakePipeline:
    """Records its calls and returns ``[median + 1, median, median - 1]`` for every step."""

    def __init__(self) -> None:
        self.calls: list[Call] = []

    def predict_quantiles(
        self,
        inputs: list[Item],
        prediction_length: int,
        quantile_levels: list[float],
        context_length: int,
    ) -> tuple[list[Floats], None]:
        """Return the quantiles of the one input, shaped (1, steps, 3)."""
        (item,) = inputs
        call = Call(
            np.array(item["target"], dtype=np.float64),
            {
                name: np.array(values, dtype=np.float64)
                for name, values in item["past_covariates"].items()
            },
            {
                name: np.array(values, dtype=np.float64)
                for name, values in item["future_covariates"].items()
            },
            prediction_length,
            list(quantile_levels),
            context_length,
        )
        self.calls.append(call)
        median = np.full(prediction_length, np.nan_to_num(call.target).mean())
        for values in call.past.values():
            median += np.nan_to_num(values).mean()
        for values in call.known.values():
            median += np.nan_to_num(values)
        return [np.stack([median + 1.0, median, median - 1.0], axis=-1)[None]], None
