"""The robust scaling that LEAR and the DDNN share: median and scaled MAD, then asinh.

Prices, loads and RES forecasts (and the target) are centred on their median, divided by their MAD
(scaled to a standard deviation) and passed through asinh. The weekday dummies at the end of the
inputs are left as they are. Everything is fitted on the training rows a model is given and
nothing else.
"""

from dataclasses import dataclass
from typing import Final, Self

import numpy as np
import numpy.typing as npt

from epp.features_lear import DOW_COLUMNS

# The MAD of a normal distribution is 0.6745 times its standard deviation.
MAD_TO_STD: Final = 0.6745

Floats = npt.NDArray[np.float64]


@dataclass(frozen=True)
class RobustAsinh:
    """Centre on the median, divide by the scaled MAD, then asinh, per column.

    A column with MAD 0 is centred only (its divisor is 1). A NaN in a column is left out of its
    median and MAD and stays NaN when transformed.
    """

    centre: Floats
    scale: Floats

    @classmethod
    def fit(cls, values: Floats) -> Self:
        """Fit the median and the scaled MAD of every column of ``values``."""
        centre = np.nanmedian(values, axis=0)
        mad = np.nanmedian(np.abs(values - centre), axis=0) / MAD_TO_STD
        return cls(centre, np.where(mad == 0.0, 1.0, mad))

    def forward(self, values: Floats) -> Floats:
        """Return the transformed ``values``."""
        return np.asarray(np.arcsinh((values - self.centre) / self.scale), dtype=np.float64)

    def inverse(self, values: Floats) -> Floats:
        """Return the ``values`` that ``forward`` turns into ``values``."""
        return np.asarray(np.sinh(values) * self.scale + self.centre, dtype=np.float64)


def transform_inputs(inputs: RobustAsinh, features: Floats) -> Floats:
    """Scale every column of ``features`` but the weekday dummies at the end."""
    split = features.shape[1] - len(DOW_COLUMNS)
    return np.hstack([inputs.forward(features[:, :split]), features[:, split:]])
