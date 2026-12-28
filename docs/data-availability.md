# Data availability

What each source publishes, when, and in which time zone and layout. Measured in Phase 2 on
2026-12-14 from the live sources. `epp.ingest.availability` is the only place that turns this into
`available_at`.

## Summary

| Series | Source | Published (D-1 = day before the delivery day D) | `available_at` |
| --- | --- | --- | --- |
| `admie.load_forecast` | ADMIE file listing, category `ISP1DayAheadLoadForecast` | v1 about 09:20 to 09:25 Athens, v2 about 13:20 to 13:25 Athens | `file_published` of each version |
| `admie.res_forecast` | ADMIE file listing, category `ISP1DayAheadRESForecast` | v1 about 09:20 to 09:25 Athens, v2 about 13:20 to 13:30 Athens | `file_published` of each version |
| `admie.res_forecast_isp`, `admie.load_forecast_isp`, `admie.mandatory_hydro`, `admie.commissioning`, `admie.reserve_up`, `admie.reserve_down` | ADMIE file listing, category `ISP1Requirements` | v1 about 09:35 to 09:45 Athens on D-1 | `file_published` of each version before the gate closure |
| `admie.available_lignite`, `admie.available_gas`, `admie.available_hydro`, `admie.available_unit.*` | ADMIE file listing, category `ISP1UnitAvailabilities` | v1 about 09:35 to 09:45 Athens on D-1 | `file_published` of each version before the gate closure |
| `henex.volume.*`, `henex.net_import.*` | HEnEx day-ahead results file, the same file as the price | about 14:15 to 14:25 on D-1 | `PUB_TIME` of the file |
| `henex.day_ahead_price` | HEnEx day-ahead results file | about 14:15 to 14:25 on D-1, one value per file | `PUB_TIME` of the file |
| `openmeteo.*` | Open-Meteo Single Runs, ECMWF IFS | model run time plus the 7 hour delay | run time plus delay |

## What it means for the 10:00 Athens issue time

The issue time stays at 10:00 Athens on D-1. Measured on 2026-12-15 over every delivery day from
2020-11-01 to 2026-12-15: the ADMIE listings (the first version published for each day), the HEnEx
`PUB_TIME` of every stored file, and the Open-Meteo run metadata.

| Series | Days with a file | Known at 10:00 on D-1 | First version, Athens time (5th, 50th, 95th, 99th percentile) |
| --- | --- | --- | --- |
| `admie.load_forecast` | 2,219 | 2,182 (98.3%) | 09:20, 09:20, 09:25, 11:10 |
| `admie.res_forecast` | 2,185 | 2,139 (97.9%) | 09:20, 09:20, 09:25, 13:25 |

- Load and RES forecast version 1 arrive at about 09:20 to 09:25 Athens time on D-1, so they are
  known at 10:00. Version 2 arrives at about 13:20, after the issue time, so a forecast issued at
  10:00 must use version 1. The store keeps both versions, so the "as of" query picks the right one.
- On 37 days (load) and 46 days (RES) the first version came after 10:00, mostly at 13:20 (14 load
  and 23 RES days in 2022 alone, at most 7 a year since). On those days, and on the days with no
  file at all (see ADMIE below), the forecast is missing at issue time. Moving the issue time would
  not help: the late versions arrive after the 13:00 gate closure. Features treat the input as
  missing, and the forecast job falls back (Phase 5).
- The price of day D is published at about 14:20 on D-1, after the issue time. It is the target,
  never an input. The price of D-1 was published on D-2 and is known at 10:00 on D-1 for every
  day except two: the files of 2021-10-28 and 2021-10-29 came out on 2021-10-29 at 11:08.
  HEnEx republished 2026-04-11 to 2026-04-15 on 2026-07-28 and 2026-07-29; the first versions
  were on time, and the store keeps the late ones as later vintages.
- The 00 UTC weather run counts as available at 07:00 UTC (run time plus 7 hours), which is 10:00
  Athens time in summer and 09:00 in winter, so it is usable at 10:00 in both seasons. Open-Meteo's
  run metadata (`https://api.open-meteo.com/data/ecmwf_ifs/static/meta.json`) gave the 12 UTC run
  of 2026-12-14 as available after 6 hours 38 minutes, inside the rule.

## ADMIE

API: `https://www.admie.gr/getOperationMarketFilewRange`, parameters `dateStart`, `dateEnd`
(inclusive) and `FileCategory`. Each entry has `file_path`, `file_fromdate`, `file_todate` and
`file_published` (`DD.MM.YYYY HH:MM`).

- `file_published` is Athens local time. Version 1 is stable at 09:20 to 09:25 across DST changes,
  which only fits a local-time stamp. The time zone is inferred from this stability, ADMIE does not
  document it.
- `file_fromdate` equals `file_todate` equals the day in the file name, for every entry (no
  duplicate URLs).
- Entries per year (load / RES): 2020 122/122 (from 2020-11), 2021 726/555, 2022 685/667,
  2023 728/727, 2024 720/719, 2025 730/702, 2026 695/696. Nearly every day has two versions.
  Some days have one (RES 2021: 150 days), a few have three or more (up to v25 in 2022).
- Days with no file at all: 17 for load and 51 for RES (for example 2022-01-20, 2022-03-18 to
  2022-03-22, 2024-09-28 to 2024-09-30). The ingest raises an error for a missing day only within 7 days after it was due; an older gap
  is logged as a warning, so a backfill over it still runs.
- Mislabelled file: `20210721_ISP1DayAheadLoadForecast_02.xlsx` (listed for 2021-07-21) holds the
  data of 2021-07-18. The parser refuses it, and the ingest skips it with a warning because the
  day is an old one (see the bad file rule in AGENTS.md).
- Same-minute uploads: `file_published` has minute resolution and is part of the stored key,
  so uploads published in the same minute would collide (for example 2022-06-04 load, `_19` and
  `_20`, both 03.06.2022 23:35, with 43 cells differing). The listing keeps only the highest `_NN`
  per day and minute.
- Publication lead: 4,399 of 4,406 load entries were published one day before the delivery day.
  A few bulk back-fills exist (for example three days at once on 2022-02-16 02:10).
- Range limit: two years in one request work, about three come back as HTML. The ingest splits the
  range into 365 day chunks.
- The listing answers HTTP 200 with an HTML page instead of JSON now and then. The fetcher retries
  (5 attempts, 3 s apart) and then fails with an error that says so.
- The site's firewall served a "Web Page Blocked" 403 page after about 170 downloads in quick
  succession, then refused connections for some time. At one request a second it still refused
  single requests: a test on 2026-12-15 got 403 for a listing sent half a second after the
  previous answer, and 200 for the same listing 3 seconds after it, with or without the
  firewall's session cookie. ADMIE documents no limit, so the client spaces its requests
  3 seconds apart, listing calls included (`ingest/ratelimit.py`).

### ISP requirements and unit availability

Categories `ISP1Requirements` and `ISP1UnitAvailabilities` (DEC-022). One file per delivery day and version, with the same listing fields as the forecasts.

- Publication, measured from the listings of every delivery day from 2020-11-01 to 2026-12-15: the first version is known at 10:00 Athens time on D-1 on 97.2% of the days for both categories (2,161 of 2,224 for the requirements, 2,174 of 2,236 for the availability). The median is 09:35 and the 99th percentile 10:20 to 10:24. Of the late days, 52 came before 11:00.
- The next version, when there is one, comes at about 10:40, after the issue time, and it can differ a lot. In the trial of DEC-022, 7 delivery days had more than one version before the gate closure: the commissioning changed on 5 of them (for 2025-10-02 from 0 MW all day to up to 514 MW) and the available gas on 5 (by 513 MW on average over the 7 days). The hydro availability and the reserves did not change. So at 10:00 the commissioning and the available gas are a first estimate.
- The versions after the gate closure (13:00 Athens on D-1) cannot be used for a day-ahead forecast. The ingest does not download them for these two categories, and a day whose versions are all later still counts as published, not as missing.
- Days with no file: 2020-11-01 to 2020-11-12 for the requirements, none for the availability.
- Requirements layout: one sheet named `<YYYYMMDD>_ISP1`, sections found by their name in column 0 (`Mandatory Hydro`, `Commissioning`, `Reserve Requirements`), each with a header row of `HH:MM` labels and a final `Total` column. There is one column per real interval, with Brussels wall-clock labels: 48 (30 minutes) up to 2025-09-30 and 96 (15 minutes) from 2025-10-01, 46 and 92 on a spring day (the labels jump from 01:30 or 01:45 to 03:00), 50 and 100 on an autumn day (the repeated hour has its own columns). The parser fails if the column count or a label does not fit the delivery day.
- A Commissioning section can hold one row with no unit name and zeros (the placeholder of an empty section, with no value in its "Total System" row). Batteries in commissioning can be negative, as published; the file of 2026-12-09 lists 18 battery units.
- Reserves are FCR + aFRR + mFRR of the `Up` and `Down` rows. `Spinning RR` and `RR` are not used.
- The same file holds the day-ahead forecasts (DEC-023), stored as their own series: `admie.res_forecast_isp` is the sum of the unit rows of `RES Forecast` (its `Total System` row), and `admie.load_forecast_isp` is the row `Non-Dispatcheble Load` (the file's spelling) of `Non-Dispatchable Load Forecast` without the `Non-Dispatcheble Losses` row. The file exists for every delivery day from 2020-11-13, so it covers the 51 days with no RES forecast file and the 17 with no load forecast file. On 2025-10-01 both equal the forecast files in all 96 intervals. On 2025-10-26 they equal them in 96 of 100: the 4 intervals of the first pass of the repeated hour (00:00Z to 00:45Z) differ, by up to 110 MW for the load and 89 MW for the RES. The forecast files have one value per wall-clock quarter-hour, and it equals the second pass (01:00Z to 01:45Z) of the requirements file.
- Availability layout: a header with the delivery day (`for DD/MM/YYYY` under `Max NetCAP Available Estimation`) and one row per unit. The value is stored per unit (`admie.available_unit.*`, DEC-060) and summed per fuel with the unit map in `ingest/admie.py`; a unit that is not in the map fails the file. The estimate is one value per delivery day, stored as one row at the start of the Brussels day with the length of that day (1380, 1440 or 1500 minutes) as its resolution.

### File layouts

| | Old (delivery days up to 2025-09-30) | New (from 2025-10-01) |
| --- | --- | --- |
| Sheet | 4 rows: date text in row 1, header numbers in row 2, `label, IPTO, values` in row 3 | 2 rows, 101 columns: header numbers in row 1, label and date then values in row 2 |
| Positions | 48 half-hours, header numbers 1 to 48 (strings or floats) | 96 quarter-hours, header numbers 1 to 96 |
| Spacer | a blank column between positions 34 and 35 | a blank column between positions 28 and 29 |

The spacer is why a file has 49 or 97 value columns for 48 or 96 positions. Positions are read
from the header numbers, not from the column index.

### DST days

Positions are wall-clock labels in Brussels time, counted from 00:00 of the delivery day. The
evidence is the spring skip in the old layout (the headers jump over the positions of 02:00 to
03:00) and the RES ramp-up and ramp-down edges: on the DST days they move by the clock change
within the day, the same way as on the neighbouring days, so the positions are not elapsed hours.

- Old layout: spring days have 46 positions (the headers skip the missing hour), autumn days have
  48 (the repeated hour appears once).
- New layout: always 96 positions, also on 2025-10-26, 2026-03-29 and 2026-10-25. On spring days
  the positions of the missing hour carry values and the end of the day is padded with a flat run.
- The parser localises position `p` as midnight plus `(p - 1)` resolutions in Europe/Brussels.
  Nonexistent wall-clock times (spring) are dropped. For the repeated autumn hour the single value
  is stored for both occurrences. A day then has 46 or 92 points (spring), 48 or 96 (normal) and
  50 or 100 (autumn), which is what `checks.check_coverage` accepts.

Not settled: which of the two autumn occurrences the single value describes. A comparison with the
HEnEx hourly load was inconclusive. Storing it for both occurrences is an assumption. The
requirements file, which has a column for each occurrence, gives the forecast value of the single
column to the second occurrence on 2025-10-26 (see the ISP requirements section).

## Open-Meteo

Free (non-commercial) limits, from https://open-meteo.com/en/pricing (read 2026-12-14): 600 calls a
minute, 5,000 an hour, 10,000 a day and 300,000 a month. A request counts as one call, and as more
only for over 10 variables or over 14 days (fractional counts). The page does not say how several
locations count. One request of ours asks for 6 locations, 4 variables and 72 hours, and counts
as 6 calls in the client's budgets, about 80% of the limits (480, 4,000 and 8,000). A backfill on
2026-12-14 answered HTTP 429 ("Hourly API request limit exceeded", `X-RateLimit-Limit: 5000`,
`X-RateLimit-Window: 3600`, `Retry-After: 699`).

## HEnEx

Files: the daily page
`https://www.enexgroup.gr/web/guest/markets-publications-el-day-ahead-market` (the current year
only, 7 days per page, newest first, paged with the `_<portlet>_cur` parameter) and the yearly
archives linked from `https://www.enexgroup.gr/el/dam-idm-archive` (2020 to 2025; the 2021 archive
holds a nested zip). There is no 2026 archive yet, so 2026 is read from the daily page. The page
also lists the file of the day after today, so a file for D appears on D-1.

- Time zone: `DELIVERY_MTU` is Brussels (CET/CEST) wall-clock time. On 2023-03-26 the label 02:00 is
  missing (23 values), and on 2021-10-31, 2024-10-27 and 2025-10-26 the label 02:00 appears twice.
  In Athens time the missing and repeated hour would be 03:00. `SORT` is the position within the
  delivery day and the lower `SORT` is the first occurrence of a repeated hour.
- The first interval is 00:00 Brussels time. `DELIVERY_DURATION` is 60 up to 2025-09-30 and 15 from
  2025-10-01. Days have 24 or 96 intervals, 23 or 92 in spring and 25 or 100 in autumn.
- Rows: a file has one row per asset and interval. The border assets GR-IT, IT-GR, GR-BG and BG-GR
  carry a neighbouring zone's price, so the rows of one interval do not all agree (this is the
  case in 680 of the 1,893 files read). The `LOAD` and `SUPPLY` rows always agree and are
  present for every interval in all 1,893 files, so the price is read from those two. The
  market clearing price ranges from -50 to 942 EUR/MWh over the history.
- `PUB_TIME` is one value per file. The median is 14:21 to 14:22 from 2020-11 to 2025-09 and 14:15
  from 2025-10, with outliers up to 17:05. It does not move with DST, so it is a local-time stamp.
- Versions: most days have only `v01`. Extra versions exist for 2020-12-16 and 2020-12-17 (v01 to
  v03), 2021-10-28 and 2021-10-29, 2022-05-31, 2023-12-13 and 2024-04-17. Each version is stored
  as its own vintage with its own `PUB_TIME`.
- Files read for this study: 1,893 across the 2020 to 2025 archives. 2020 holds 61 days from
  2020-11-01.
- Volumes and border flows (DEC-022): the same file gives them. Each row has `SIDE_DESCR` (Buy or
  Sell), `ASSET_DESCR`, `CLASSIFICATION` and `TOTAL_TRADES` in MW. A supply row counts as Sell
  minus Buy by its classification (`Lignite`, `Natural Gas`, `Big Hydro`, `RES` and
  `CRETE RENEWABLES` together, `CRETE CONVENTIONAL`), the load as Buy minus Sell, and a border as
  imports (Sell on `<zone>-GR`) minus exports (Buy on `GR-<zone>`) for AL, BG, IT, MK and TR. Batteries
  (asset `STORAGE`) are in the 2026 files and not in the archives up to 2025; they count as Sell minus
  Buy, so charging is negative. An interval with no row for a series is 0. So the volumes of delivery day D are known about 14:20
  on D-1, after the 10:00 issue time: at the issue time of D the latest known are those of D-1.
- The volumes balance (supply + net imports + other = load) within 1 MW in 1,887 of the 1,893
  files. The six that do not: 2020-12-16 v01 and v02 and 2020-12-17 v01 (the Italy rows are on the
  wrong side: Buy on `IT-GR` and Sell on `GR-IT`, up to 508 MW), 2022-05-31 (one interval, 356 MW),
  2022-07-18 (four intervals, up to 12 MW) and 2023-12-13 (500 MW, an import row seems to be
  missing). A border row on the wrong side goes to `henex.volume.other` with a warning, like every
  other row that fits no series. The supply rows of 2020 have an empty classification in 6 files
  (up to 2 MW); they go to `henex.volume.other` without a warning.

Not settled: whether `PUB_TIME` is Athens or Brussels time. The files carry no `Last-Modified`
header, the Wayback captures were too sparse around 11:00 to 13:30 UTC, and no documentation was
found. The ingest reads it as Brussels time, like `DELIVERY_MTU` in the same file. That is the
later UTC instant, so it can only delay availability, never leak.

## Terms of use

- HEnEx (https://www.enexgroup.gr/en/terms-of-use, section II): the data belongs to EnEx Group or
  credited providers. It may be downloaded, stored and used for trading on EnEx markets and for the
  firm's own analysis or research with notices intact. Republishing, retransmitting or
  redistributing it, including on other websites, is prohibited, and any other use needs prior
  written consent. The maintainer decided to commit a few real files as test fixtures anyway
  (DEC-018).
- ADMIE (https://www.admie.gr/en/terms-and-services): contents are provided "as is" and frames of
  other sites are not allowed. No copyright notice or reuse licence was found for the files.
- Open-Meteo: CC BY 4.0, attribution in the README.
