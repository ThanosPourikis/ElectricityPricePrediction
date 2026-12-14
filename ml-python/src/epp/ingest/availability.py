"""The single place that decides when each value could first be known (``available_at``).

ADMIE and HEnEx record when each file was published, so that time is the availability. A
weather run is served a fixed delay after its nominal run time, which is provisional. Change a
rule here and nowhere else.
"""

from datetime import datetime, timedelta
from typing import Final

WEATHER_SERIES_PREFIX: Final = "openmeteo."
PUBLISHED_SERIES_PREFIXES: Final = ("admie.", "henex.")

# Weather: a model run is served this long after its nominal run time. Provisional.
WEATHER_PUBLICATION_DELAY: Final = timedelta(hours=7)


def available_at(series_id: str, issued_at: datetime) -> datetime:
    """Return the UTC time from which a value issued at ``issued_at`` counts as known.

    ``issued_at`` is the publication time of the ADMIE or HEnEx file, or the weather model run.
    """
    if series_id.startswith(WEATHER_SERIES_PREFIX):
        return issued_at + WEATHER_PUBLICATION_DELAY
    if series_id.startswith(PUBLISHED_SERIES_PREFIXES):
        return issued_at
    msg = f"no availability rule for series {series_id}"
    raise ValueError(msg)
