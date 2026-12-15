"""Forecast models. ``SPECS`` names every variant of every family."""

from typing import Final

from epp.models import lear, ridge

Spec = ridge.RidgeSpec | lear.LearSpec

SPECS: Final[dict[str, Spec]] = {**ridge.SPECS, **lear.SPECS}
