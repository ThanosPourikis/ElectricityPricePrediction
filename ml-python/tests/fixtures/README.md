# Test fixtures

Keep fixtures small. Recorded responses are saved unmodified.

## `entsoe/synthetic/` (synthetic)

Hand-built XML that follows the documented ENTSO-E `Publication_MarketDocument` and
`GL_MarketDocument` structure. It is not real data: the values are simple ramps. Each file is
named for what it tests (hourly day, 15 minute day on 2025-10-01, A03 curve with omitted
positions, the 100 quarter-hour day 2025-10-26, the 92 quarter-hour day 2026-03-29, the
no-data acknowledgement, and day-ahead load, solar and wind for 2026-03-29).

These are replaced by real recordings once an ENTSO-E token exists. Windows to record:
delivery days 2025-09-30 to 2025-10-02, 2025-10-25 to 2025-10-27 and 2026-03-28 to 2026-03-30.

## `openmeteo/` (recorded)

Real responses from the Open-Meteo Single Runs API (`ecmwf_ifs`, six cities, 72 hours), for the
runs 2025-10-25T00:00, 2025-10-25T12:00 and 2025-10-26T00:00 UTC.

Weather data by Open-Meteo.com (https://open-meteo.com/), licensed CC BY 4.0.

## Recording

From the repository root:

```sh
uv --directory ml-python run python scripts/record_fixtures.py openmeteo \
    --run 2025-10-25T00:00 --run 2025-10-25T12:00 --run 2025-10-26T00:00
EPP_ENTSOE_API_TOKEN=... uv --directory ml-python run python scripts/record_fixtures.py entsoe \
    --start 2025-10-25 --end 2025-10-27
```

The script uses the ingest clients and writes the response bytes to `tests/fixtures/<source>/`.
ENTSO-E recordings are named `<series id>_<start>_<end>.xml`.
