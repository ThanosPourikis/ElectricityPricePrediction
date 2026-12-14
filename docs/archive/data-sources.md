# Data sources used by the thesis

Facts recovered from the old branches. No code, and nothing here has been re-verified against the live sites.

## HEnEx (ENEX) day-ahead results

- Daily result files are named `YYYYMMDD_EL-DAM_ResultsSummary_EN_v01.xlsx`.
- They are listed on the HEnEx "markets publications, day-ahead market" page (a Liferay asset publisher, paged) and downloaded through `https://www.enexgroup.gr/el/c/document_library/get_file?uuid=...`.
- The page `https://www.enexgroup.gr/el/dam-idm-archive` lists yearly zip archives for the day-ahead market (DAM) and the intraday auctions (LIDA1, LIDA2, LIDA3).
- In a result file, the price row is the row after the cell "Market Clearing Price" in column 0. The delivery date is in row 1, column 0, and the hours follow. The old parser treated times as Europe/Athens local time (to be checked).
- Prices before October 2025 are hourly.
- The old `new_smp` branch stored DAM, LIDA1, LIDA2 and LIDA3 as four tables of `(timestamp primary key, value float)`.

## IPTO (ADMIE) file API

- `https://www.admie.gr/getOperationMarketFilewRange?dateStart=YYYY-M-D&dateEnd=YYYY-M-D&FileCategory=<category>` returns JSON with a `file_path` for each published xlsx file.
- The thesis used it for the ISP1 requirements (load and RES forecasts) and for the unit availability files.
- The exact `FileCategory` names were kept in a gitignored config file and are not recorded.

## Other

- The thesis history starts at 2020-11-01 (go-live of the Greek target model).
- Weather came from Dark Sky (shut down in 2023) for Athens, Thessaloniki, Patra, Pireas, Hraklio and Larissa.
