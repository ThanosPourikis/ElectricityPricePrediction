"""Forecast models. ``SPECS`` names every variant of every family."""

from typing import Final

from epp.models import chronos, ddnn, lear, ridge, trees

Spec = ridge.RidgeSpec | lear.LearSpec | trees.TreeSpec | ddnn.DdnnSpec | chronos.ChronosSpec

SPECS: Final[dict[str, Spec]] = {
    **ridge.SPECS,
    **lear.SPECS,
    **trees.SPECS,
    **ddnn.SPECS,
    **chronos.SPECS,
}
