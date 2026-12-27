"""Forecast models. ``SPECS`` names every variant of every family."""

from typing import Final

from epp.models import average, chronos, ddnn, lear, ridge, tabpfn, trees

Spec = (
    ridge.RidgeSpec
    | lear.LearSpec
    | trees.TreeSpec
    | ddnn.DdnnSpec
    | chronos.ChronosSpec
    | tabpfn.TabpfnSpec
    | average.AverageSpec
)

SPECS: Final[dict[str, Spec]] = {
    **ridge.SPECS,
    **lear.SPECS,
    **trees.SPECS,
    **ddnn.SPECS,
    **chronos.SPECS,
    **tabpfn.SPECS,
    **average.SPECS,
}
