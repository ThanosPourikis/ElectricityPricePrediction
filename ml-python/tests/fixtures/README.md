# Test fixtures

Keep fixtures small (each file here is under 100 KB). Recorded files are saved unmodified.

## `henex/` (recorded)

Real HEnEx day-ahead market result files (`<YYYYMMDD>_EL-DAM_Results_EN_v01.xlsx`) for the
delivery days 2024-10-27 (autumn DST, hourly), 2025-09-30 (last hourly day), 2025-10-01 (first
15 minute day), 2025-10-26 (autumn DST, 15 minute) and 2026-03-29 (spring DST, 15 minute).

Source: Hellenic Energy Exchange (EnEx Group), https://www.enexgroup.gr/. The terms of use
(https://www.enexgroup.gr/en/terms-of-use) say the data belongs to EnEx Group or its credited
providers and prohibit republishing and redistribution without prior written consent. The
maintainer decided to commit these few files as test fixtures anyway (DEC-018 in
`docs/decisions.md`); they are removed if EnEx Group objects.

## `admie/` (recorded)

Real ADMIE (IPTO) day-ahead forecast files and the file-API listings that name them, for the
same delivery days as `henex/`.
`<YYYYMMDD>_ISP1DayAheadLoadForecast_<nn>.xlsx` and `..._ISP1DayAheadRESForecast_<nn>.xlsx` are
the published versions (`nn` counts uploads, so the second version can be `_03`), and
`listing_<category>_<YYYYMMDD>.json` is the listing answer for that day with `file_published`.
Both layouts (4-row 48 half-hour sheet up to 2025-09-30, 2-row 96 quarter-hour sheet from
2025-10-01) are covered.

`<YYYYMMDD>_ISP1Requirements_01.xlsx` (delivery days 2023-06-15 with two units in commissioning,
2025-03-30 spring, 2025-10-01 first 15 minute day and 2025-10-26 autumn) and
`<YYYYMMDD>_ISP1UnitAvailabilities_01.xlsx` (2020-11-01 and 2026-12-09) are version 1 of the ISP
requirements and unit availability files, copied unmodified from the published files. They have no
recorded listing; the tests build the listing entries.

Source: https://www.admie.gr/. The site's terms of service
(https://www.admie.gr/en/terms-and-services) give no reuse licence or copyright notice for the
files. They are committed as test fixtures by the maintainer's decision (DEC-018).

## `openmeteo/` (recorded)

Real responses from the Open-Meteo Single Runs API (`ecmwf_ifs`, six cities, 72 hours), for the
runs 2025-10-25T00:00, 2025-10-25T12:00 and 2025-10-26T00:00 UTC.

Weather data by Open-Meteo.com (https://open-meteo.com/), licensed CC BY 4.0.

## Recording

From the repository root:

```sh
uv --directory ml-python run python scripts/record_fixtures.py openmeteo \
    --run 2025-10-25T00:00 --run 2025-10-25T12:00 --run 2025-10-26T00:00
uv --directory ml-python run python scripts/record_fixtures.py henex \
    --day 2024-10-27 --day 2025-09-30 --day 2025-10-01 --day 2025-10-26 \
    --day 2026-03-29
uv --directory ml-python run python scripts/record_fixtures.py admie \
    --day 2024-10-27 --day 2025-09-30 --day 2025-10-01 --day 2025-10-26 \
    --day 2026-03-29
```

`--day` is a delivery day and can be repeated. `--run` takes a UTC time (no offset means UTC);
any other offset is refused. The HEnEx archives are cached under `EPP_DATA_DIR`, so the first
recording of a past year downloads 15 to 30 MB. ADMIE downloads are paced on purpose: its
firewall blocks an IP after a burst of requests.

The script uses the ingest code and writes the bytes to `tests/fixtures/<source>/`.
