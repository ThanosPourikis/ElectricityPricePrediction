"""The single place that decides when each value could first be known (``available_at``).

These are the documented deadlines, not measured publication times. The availability study
confirms or changes them; change them here and nowhere else.
"""

from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from typing import Final

from epp.ingest.entsoe import LOAD_SERIES, PRICE_SERIES, SOLAR_SERIES, WIND_ONSHORE_SERIES
from epp.timegrid import MARKET_TZ, delivery_day

WEATHER_SERIES_PREFIX: Final = "openmeteo."


@dataclass(frozen=True)
class DayAheadRule:
    """A value for delivery day D (Brussels) is known at ``local_time`` on D-1, Brussels time."""

    local_time: time
    source: str


# Regulation (EU) 543/2013, article 12.1(d): day-ahead prices, one hour after the 12:00
# (Brussels) gate closure.
PRICE_RULE: Final = DayAheadRule(time(13, 0), "Reg. 543/2013 art. 12.1(d)")
# Article 6.1(b): the day-ahead load forecast, two hours before gate closure.
LOAD_FORECAST_RULE: Final = DayAheadRule(time(10, 0), "Reg. 543/2013 art. 6.1(b)")
# Article 14.1(d): the day-ahead generation forecast for wind and solar, by 18:00 on D-1.
GENERATION_FORECAST_RULE: Final = DayAheadRule(time(18, 0), "Reg. 543/2013 art. 14.1(d)")

ENTSOE_RULES: Final[dict[str, DayAheadRule]] = {
    PRICE_SERIES: PRICE_RULE,
    LOAD_SERIES: LOAD_FORECAST_RULE,
    SOLAR_SERIES: GENERATION_FORECAST_RULE,
    WIND_ONSHORE_SERIES: GENERATION_FORECAST_RULE,
}

# Weather: a model run is served this long after its nominal run time. Provisional.
WEATHER_PUBLICATION_DELAY: Final = timedelta(hours=7)


def available_at(series_id: str, ts_utc: datetime, issued_at: datetime | None = None) -> datetime:
    """Return the UTC time from which the value for ``ts_utc`` counts as known.

    ``issued_at`` (the model run time) is required for weather series.
    """
    if series_id.startswith(WEATHER_SERIES_PREFIX):
        if issued_at is None:
            msg = f"{series_id} needs issued_at"
            raise ValueError(msg)
        return issued_at + WEATHER_PUBLICATION_DELAY
    rule = ENTSOE_RULES.get(series_id)
    if rule is None:
        msg = f"no availability rule for series {series_id}"
        raise ValueError(msg)
    day_before = delivery_day(ts_utc, MARKET_TZ) - timedelta(days=1)
    return datetime.combine(day_before, rule.local_time, tzinfo=MARKET_TZ).astimezone(UTC)
