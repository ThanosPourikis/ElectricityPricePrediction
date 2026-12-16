"""Forecast models. ``SPECS`` names every variant of every family."""

from typing import Final

from epp.models import lear, ridge, trees

Spec = ridge.RidgeSpec | lear.LearSpec | trees.TreeSpec

SPECS: Final[dict[str, Spec]] = {**ridge.SPECS, **lear.SPECS, **trees.SPECS}
