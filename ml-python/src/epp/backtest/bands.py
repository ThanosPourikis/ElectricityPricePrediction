"""P10 and P90 bands: a forecast plus quantiles of the model's own recent errors.

For delivery day D and Brussels hour h the band is the forecast plus the 10% and 90% quantiles of
(actual minus forecast) over the quarter-hours of hour h of the 56 days before D. Only days before
D count: their prices are known at the issue time of D. Every model gets its band the same way.
"""

from collections.abc import Sequence
from datetime import date

import numpy as np
import numpy.typing as npt
import pandas as pd

from epp.timegrid import MARKET_TZ

BAND_DAYS = 56
LOW, HIGH = 0.1, 0.9
# The most quarter-hours a Brussels hour has on a day: the repeated autumn hour, twice 4.
_MAX_PER_HOUR = 8


def _offsets(cube: npt.NDArray[np.float64], index: int) -> npt.NDArray[np.float64]:
    """Return the quantiles ``LOW`` and ``HIGH`` of the errors in the 56 days before ``index``.

    ``cube`` holds the errors per (day, hour, quarter-hour of the hour). The result has the shape
    (2, 24), and an hour without any error is NaN.
    """
    window = cube[max(0, index - BAND_DAYS) : index].transpose(1, 0, 2).reshape(24, -1)
    offsets = np.full((2, 24), np.nan)
    seen = ~np.isnan(window).all(axis=1)
    if seen.any():
        offsets[:, seen] = np.nanquantile(window[seen], [LOW, HIGH], axis=1)
    return offsets


def add_bands(
    forecasts: pd.DataFrame, actual: pd.Series, models: Sequence[str], first: date
) -> pd.DataFrame:
    """Return the rows of the days from ``first`` with ``<model>_p10`` and ``<model>_p90`` added.

    ``forecasts`` has ``day`` (consecutive days), ``ts_utc`` and one column per model, and starts
    at least 56 days before ``first``, so each day from ``first`` has a full window of errors.
    ``actual`` is the price per ``ts_utc`` as known at the issue time of the next day. The band of
    a model is NaN where it has no error in the window.
    """
    days = sorted(forecasts["day"].unique())
    position = forecasts["day"].map({day: i for i, day in enumerate(days)}).to_numpy(dtype=np.int_)
    hour = forecasts["ts_utc"].dt.tz_convert(MARKET_TZ).dt.hour.to_numpy(dtype=np.int_)
    nth = forecasts.groupby([position, hour]).cumcount().to_numpy(dtype=np.int_)
    wanted = [i for i, day in enumerate(days) if day >= first]
    rows = np.isin(position, wanted)
    result = forecasts[rows].reset_index(drop=True)
    for model in models:
        error = actual.reindex(forecasts["ts_utc"]).to_numpy() - forecasts[model].to_numpy()
        cube = np.full((len(days), 24, _MAX_PER_HOUR), np.nan)
        cube[position, hour, nth] = error
        offsets = np.full((len(days), 2, 24), np.nan)
        for i in wanted:
            offsets[i] = _offsets(cube, i)
        spread = offsets[position[rows], :, hour[rows]]  # (row, 2)
        result[f"{model}_p10"] = result[model] + spread[:, 0]
        result[f"{model}_p90"] = result[model] + spread[:, 1]
    return result
