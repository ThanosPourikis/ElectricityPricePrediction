"""An equal-weight average of pretrained models: nothing is fitted, nothing is tuned.

``average`` is the mean of Chronos-2 and TabPFN-2 on the ``base`` group, ``average_full`` the mean
of Chronos-2 and TabPFN-2 on every group. Each member has a band of its own, and so does the
average: the mean of their 10% and 90% quantiles (the mean of sorted quantiles stays sorted). The
forecast itself is computed from the walk-forward runs of the members by ``average`` in
``backtest/walk_forward.py``, so this module only says which models are averaged.
"""

from dataclasses import dataclass
from datetime import date
from typing import Final

from epp.models import chronos, tabpfn

# The models a member may be: each one has a band of its own.
_MEMBERS: Final[dict[str, chronos.ChronosSpec | tabpfn.TabpfnSpec]] = {
    **chronos.SPECS,
    **tabpfn.SPECS,
}


@dataclass(frozen=True)
class AverageSpec:
    """The names of the models whose forecasts are averaged with equal weights."""

    members: tuple[str, ...]

    def first_train_day(self, block_start: date) -> date:
        """Return the first day of the history the members need for the block at ``block_start``."""
        return min(_MEMBERS[member].first_train_day(block_start) for member in self.members)


SPECS: Final = {
    "average": AverageSpec(("chronos", "tabpfn")),
    "average_full": AverageSpec(("chronos", "tabpfn_full")),
}
