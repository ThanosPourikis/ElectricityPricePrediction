# Decision log

Append-only record of consequential decisions: architecture, ML method, data, security and tooling. [PLAN.md](PLAN.md) says what gets built and when; this file says why a choice was made and what evidence would change it.

## How to use it

- Read this log before reopening a recorded decision. If its conditions still hold, follow it.
- Add a new entry for each consequential choice. Do not rewrite old entries: to change one, add a new entry, mark the old one `Superseded by DEC-NNN`, and say what evidence changed.
- Keep entries short and concrete. Link code, tests, backtest runs or docs. Separate verified facts from assumptions.
- ML decisions cite evidence: a backtest run, a metric table or a Diebold-Mariano result. A decision made before the evidence exists is `Proposed`.
- Status is one of `Proposed`, `Accepted`, `Rejected`, `Superseded by DEC-NNN`.

### Template

```md
### DEC-NNN: Short title

- Status: Proposed | Accepted | Rejected | Superseded by DEC-NNN
- Date: YYYY-MM-DD
- Area: architecture | ml | data | security | tooling
- Context: the problem and the constraints
- Decision: what was chosen
- Evidence: what supports it (links, numbers), or what would confirm it
- Revisit when: the condition that would reopen it
```

## Decisions

### DEC-001: Python owns all ML; a thin Go API serves results

- Status: Superseded by DEC-013
- Date: 2026-12-14
- Area: architecture
- Context: the product is a forecaster. The ML ecosystem is Python; a Go API is wanted for the product layer.
- Decision: Python does ingestion, features, training, backtesting and the daily forecast, and writes results to Postgres. Go reads Postgres and serves the API. gRPC is used only for control calls (train, forecast, score, health). Phases 1 to 4 build the forecaster with no Go.
- Evidence: forecasts are daily batch output, so serving needs no model in the request path.
- Revisit when: a use case needs online inference per request.

### DEC-002: No Feast, Redis or Garage

- Status: Accepted
- Date: 2026-12-14
- Area: architecture
- Context: the 2024 refactor plan (docs/archive/READMETODO.md) listed a feature store, Redis and S3-compatible storage.
- Decision: leave them out. Features are built "as of" the issue time from Postgres; MLflow artifacts go on a local volume.
- Evidence: one bidding zone, one daily batch forecast; three more services add no forecast quality.
- Revisit when: online features or several deployments sharing artifacts are needed.

### DEC-003: Thesis models are recreated, not ported

- Status: Accepted
- Date: 2026-12-14
- Area: ml
- Context: the 2021 code used a shuffled train/test split on time series and mismatched LSTM windows and scalers.
- Decision: rebuild Ridge, KNN, XGBoost and LSTM from the problem definition. The thesis numbers are not a baseline.
- Evidence: the leakage is in the 2021 code at tag `1.0.0`.
- Revisit when: never; the old numbers cannot be made valid.

### DEC-004: Keep 2020-2025 hourly history, expanded to 15 minutes

- Status: Proposed
- Date: 2026-12-14
- Area: ml
- Context: the day-ahead market moved to 15-minute periods for delivery from 1 Oct 2025, so post-change history is short.
- Decision: expand hourly prices to 15 minutes, mark them `mtu_minutes=60`, and train on the full history.
- Evidence: to come from the Phase 3 backtest, which compares this with training on post-change data only.
- Revisit when: the Phase 3 comparison is in.

### DEC-005: LEAR is the benchmark to beat

- Status: Accepted
- Date: 2026-12-14
- Area: ml
- Context: naive forecasts are easy to beat and say little about a model's value.
- Decision: every model is compared with the EPF naive forecast and with LEAR (lasso autoregressive), with Diebold-Mariano tests. A model "wins" only if it beats LEAR significantly.
- Evidence: LEAR is the standard open benchmark in the electricity price forecasting literature.
- Revisit when: a stronger open benchmark becomes standard.

### DEC-006: Caddy instead of Nginx, no micro-cache

- Status: Superseded by DEC-014
- Date: 2026-12-14
- Area: architecture
- Context: the 2024 plan used Nginx with a micro-cache on `/`.
- Decision: use Caddy as the reverse proxy (automatic HTTPS, short config). No micro-cache. If the host already runs a proxy (for example Coolify), use it.
- Evidence: the frontend is static files, so a cache in front of it gains nothing.
- Revisit when: a page is rendered per request and is expensive.

### DEC-007: GitHub-hosted runners

- Status: Accepted
- Date: 2026-12-14
- Area: security
- Context: self-hosted runners are used elsewhere.
- Decision: CI runs on GitHub-hosted runners.
- Evidence: the repository is public, so hosted minutes are free, and a self-hosted runner would run code from fork pull requests.
- Revisit when: the repository becomes private. A deploy-only runner that never runs pull request code is a separate decision.

### DEC-008: `uv audit` for the dependency audit

- Status: Accepted
- Date: 2026-12-14
- Area: tooling
- Context: pip-audit with `--strict` fails on the local editable package, and the workaround uninstalled it after every audit.
- Decision: use `uv audit --locked` (a uv preview feature) on the lock file.
- Evidence: checked on 2026-12-14 that it exits non-zero for a lock file with a known-vulnerable package.
- Revisit when: `uv audit` changes behaviour, or leaves preview.

### DEC-009: Develop in WSL, `make` as the task runner

- Status: Accepted
- Date: 2026-12-14
- Area: tooling
- Context: development was on Windows, where `just` was chosen because `make` is not native there. The maintainer's other projects are developed in WSL with a `Makefile`.
- Decision: develop inside WSL (Ubuntu) with the checkout on the Linux filesystem, and replace the `justfile` with a `Makefile` of phony recipes. CI uses the `make` that ships on the Ubuntu runners, so the `setup-just` step goes.
- Evidence: in WSL, `make` needs no extra install, and the shell, paths and line endings match CI.
- Revisit when: development has to happen natively on Windows again.

### DEC-010: dbmate for migrations, run from its container image

- Status: Accepted
- Date: 2026-12-14
- Area: tooling
- Context: the schema is plain SQL shared by Python now and Go (sqlc) in Phase 6. Python never creates tables. Docker is already needed for Postgres and Testcontainers.
- Decision: dbmate migrations in `db/migrations/`, run from the digest-pinned `ghcr.io/amacneil/dbmate` image by `make migrate`, and by the integration tests against their disposable Postgres. Postgres is the official image, major version 19.
- Evidence: dbmate is a single binary with up and down sections in one plain SQL file, and sqlc reads its format. goose would need a Go toolchain or a downloaded binary before any Go exists.
- Revisit when: the Go service needs to embed and run migrations itself.

### DEC-011: Own ENTSO-E client instead of entsoe-py

- Status: Superseded by DEC-016
- Date: 2026-12-14
- Area: data
- Context: storage is bitemporal, and the parser must be tested on recorded responses across DST changes, curve types and the October 2025 MTU change. entsoe-py 1.0.0 (checked 2026-12-14) returns pandas objects without the document metadata, has no request timeout by default, waits 60 s between retries, and pulls in pandas, requests, pytz and beautifulsoup4.
- Decision: a small client on httpx (explicit timeout, retries with backoff, request rate limit) and a parser on defusedxml that turns each TimeSeries Period into points at its own resolution, filling A03 curves. No pandas in Phase 2.
- Evidence: the parser is unit tested on synthetic XML for the MTU change, both DST changes and A03 curves, to be replaced by real recordings once the token exists.
- Revisit when: ENTSO-E replaces the API, or the parser grows into a copy of entsoe-py.

### DEC-012: Weather from Open-Meteo single runs of ECMWF IFS, from 2024-03-14

- Status: Accepted
- Date: 2026-12-14
- Area: data
- Context: features must use weather forecasts as issued before the issue time. The Historical Forecast API stitches the first hours of each run, so it holds short-lead values that were not known at issue time. The Previous Runs API is defined by lead time, not by run, and its archive starts in January 2024 for most models.
- Decision: ingest the 00 UTC and 12 UTC runs of `ecmwf_ifs` from the Single Runs API (`run=` init time), 72 hours ahead, hourly, per city. Each run is a vintage: `available_at` is the run time plus a publication delay measured in the availability study. There is no as-issued weather before 2024-03-14, and observed or reanalysis weather is never used instead. Phase 3 handles the shorter weather history.
- Evidence: probe on 2026-12-14: the 2024-03-14T00:00 run is served and 2024-03-13T00:00 is not; at 12:46 UTC the 06 UTC run of the day was served and the 12 UTC run was not. Data is CC BY 4.0 with the attribution "Weather data by Open-Meteo.com".
- Revisit when: a source with longer as-issued history at the needed lead time appears, or the measured delay makes the 00 UTC run late for the issue time.

### DEC-013: Batch jobs on a schedule, Postgres as the only interface

- Status: Accepted
- Date: 2026-12-14
- Area: architecture
- Context: ingest, forecast, scoring and training are daily or weekly batch work. DEC-001 kept a Go API and gRPC control calls carried over from the earlier refactor plan, but nothing needs them: no model is in a request path, and no outside consumer triggers runs.
- Decision: every task is an `epp` CLI command (`ingest`, `forecast`, `score`, `train`, `export`) that runs and exits. A scheduler container (supercronic, in the ml-python image) starts them. Postgres is the only store and the only interface between jobs. One training run at a time is enforced with a Postgres advisory lock. There is no long-running Python service, no gRPC and no Go API, and ml-python publishes no ports. Python still owns all ML. Supersedes DEC-001.
- Evidence: the jobs are tested with the same Testcontainers setup as ingest, and a failed job is a non-zero exit code that the scheduler and the alerting see.
- Revisit when: an outside consumer needs a queryable API or needs to trigger runs.

### DEC-014: Static site built from a daily JSON export

- Status: Accepted
- Date: 2026-12-14
- Area: architecture
- Context: the site shows forecasts, scores and a leaderboard that change once a day. DEC-006 put Caddy in front of a Go API.
- Decision: `epp export` writes versioned JSON, validated against JSON Schemas in `schemas/`. A static Vite and TypeScript site reads only that JSON and is published to static hosting with HTTPS and security headers. There is no API server, no write endpoint and no reverse proxy of our own, and the database is never reachable from outside the host. Supersedes DEC-006.
- Evidence: daily data needs no per-request server; a static site has no server to patch, authenticate or rate limit.
- Revisit when: data must be queried per request (custom ranges, several zones) or an outside consumer needs an API.

### DEC-015: Run tracking and the model registry in Postgres, no MLflow

- Status: Accepted
- Date: 2026-12-14
- Area: ml
- Context: DEC-002 kept MLflow with artifacts on a local volume. With no services left (DEC-013), MLflow would be the only server besides Postgres.
- Decision: every backtest and training run is a Postgres row with its reproducibility metadata (git SHA, `uv.lock` hash, data window, dataset hash, config, seed) and metrics. Model artifacts are files on a volume, referenced by checksum. The `production` alias is a row guarded by a unique index. A generated report gives the leaderboard with Diebold-Mariano tests. This replaces the MLflow part of DEC-002.
- Evidence: one target and a handful of model families; the comparison needed is a leaderboard with significance tests, which a query and a report produce.
- Revisit when: experiment comparisons become frequent enough that a tracking UI pays for itself.

### DEC-016: Greek sources: HEnEx for the price, ADMIE for the forecasts

- Status: Accepted
- Date: 2026-12-14
- Area: data
- Context: the thesis already fetched the price from HEnEx result files and the forecasts from the ADMIE file API with short scripts (tag `1.0.0`: `data/get_SMP_files.py`, `data/ADMHE_files.py`, `data/isp_data.py`). They were removed in Phase 1, and Phase 2 first used ENTSO-E instead. The ENTSO-E API returns only the latest version of a forecast and no publication time, needs a token, and led to about 500 lines of client, parser and HTTP code. HEnEx and ADMIE are the original publishers (ENTSO-E republishes their data).
- Decision: the day-ahead price comes from the HEnEx day-ahead result files, and the day-ahead load and RES forecasts from the ADMIE file API. Every published version is kept, and its `available_at` is the publication time the source records. The code follows the thesis scripts: `requests` with a timeout and retries, BeautifulSoup where a page must be read, `pandas.read_excel` for the files. ENTSO-E and its token are dropped. Supersedes DEC-011.
- Evidence: probe on 2026-12-14: ADMIE lists both versions of `ISP1DayAheadLoadForecast` for 2020-11-02 and 2023-06-01 with `file_published` times on D-1 (09:20 and 13:20), and for 2026-12-14 (09:25 and 13:25). The HEnEx day-ahead archive page answers. Checked in Phase 2 (see `docs/data-availability.md`): the RES categories do answer JSON (the probe hit ADMIE's occasional HTML answer, which is retried), they are published about 09:20 to 09:25 and 13:20 to 13:25 Athens time, the files have two layouts split at 2025-10-01, and HEnEx files exist back to 2020-11-01.
- Revisit when: a source stops publishing, its history has gaps the other could fill, or a series is needed that only ENTSO-E has.

### DEC-017: Zero running cost

- Status: Accepted
- Date: 2026-12-14
- Area: architecture
- Context: this is a personal, non-commercial project. Nothing should need a paid API, a paid plan or a paid server.
- Decision: only free data sources (HEnEx and ADMIE public files; Open-Meteo's free non-commercial tier, within its limits of 10,000 calls a day) and free hosting (the maintainer's own machine or a free tier for the jobs and Postgres; free static hosting such as GitHub Pages for the site). A source or service that needs payment is not added.
- Evidence: the data volume is small (one bidding zone, a few series, daily batch jobs), well inside free limits.
- Revisit when: a free tier disappears or its limits are reached.

### DEC-018: Real HEnEx and ADMIE files as test fixtures

- Status: Accepted
- Date: 2026-12-14
- Area: testing
- Context: the parsers need tests on the real file layouts (both ADMIE layouts, the MTU change, both DST days). The HEnEx terms of use (https://www.enexgroup.gr/en/terms-of-use, section II) allow download and own analysis but prohibit republishing or redistribution without written consent. The ADMIE terms (https://www.admie.gr/en/terms-and-services) give no reuse licence. Generated files in the same layout were the alternative.
- Decision: the maintainer chose to commit a small set of real files (5 HEnEx results files, 20 ADMIE forecast files with their listings, about 790 KB) under `ml-python/tests/fixtures/`, with the source and its terms named in the fixtures README.
- Evidence: real files catch layout details that generated files would only copy from our own reading of them (for example the border assets that carry a neighbouring zone's price).
- Revisit when: HEnEx or ADMIE objects, in which case the files are removed and replaced by generated ones.

### DEC-019: Self-hosted behind a Cloudflare Tunnel, plain Postgres stays

- Status: Accepted (the part on backups is replaced by DEC-046)
- Date: 2026-12-14
- Area: architecture
- Context: DEC-017 left the host open (the maintainer's machine or a free tier). The maintainer will host everything on their own machine and expose the site through Cloudflare. Turso (hosted SQLite) was suggested as the database.
- Decision: Postgres, the scheduler and a static file server run with Docker Compose on the maintainer's home server, a laptop (the runtime budget in docs/PLAN.md). There are no database backups: every source keeps its history (ADMIE lists every version with its publication time, HEnEx has yearly archives, Open-Meteo keeps past runs), so the database is rebuilt by re-ingesting. What a rebuild loses is the record of forecasts issued live and their daily scores; backtests regenerate the rest. The maintainer accepts that loss. The site is exposed only through a Cloudflare Tunnel, with no inbound port, and nothing else is routed through it. Phase 7 in docs/PLAN.md lists the hardening steps and the checks that prove them. Postgres stays the store; Turso is not adopted.
- Evidence: the Cloudflare Tunnel is free and connects outbound only, so the home network needs no open port. Turso's free plan (5 GB, 500 million rows read and 10 million rows written a month, per its pricing page on 2026-12-14) would hold the data, but: the store relies on Postgres features (`DISTINCT ON` for the as-of query, `timestamptz`, the dbmate and Testcontainers setup), so moving means rewriting the store, migrations and integration tests; reads are metered per row scanned, and walk-forward backtests rescan the history for every forecast origin, which could reach the monthly read limit; and with the jobs on the same machine as the data, a cloud database adds a network dependency and gives nothing back. TimescaleDB is not needed either: the history is about 4 million rows (roughly 0.6 to 0.7 GB, growing by about 1 million rows a year, an estimate from row counts), which plain Postgres serves quickly with the `(series_id, ts_utc, available_at)` index; models aggregate in pandas, so continuous aggregates would go unused, and compression only matters when disk is short. It is an extension of the same Postgres, so adopting it later is one migration. Cloudflare Pages was the alternative for the site; the tunnel was chosen to keep everything on one machine.
- Revisit when: the machine cannot stay on, or the data must be reachable from somewhere else (Turso); the observation table passes about 100 million rows, as-of queries get slow despite the index, or the disk fills (TimescaleDB).

### DEC-020: Live tests run locally, not on GitHub

- Status: Accepted
- Date: 2026-12-15
- Area: testing
- Context: Phase 2 planned a manual and nightly GitHub workflow that runs the live test, a real 3-day ingest of HEnEx, ADMIE and Open-Meteo. Its first run (2026-12-14) failed: HEnEx answered `https://www.enexgroup.gr/el/dam-idm-archive` with HTTP 403 on the GitHub runner, while the same request from the maintainer's home connection got 200. HEnEx seems to block datacenter addresses. A self-hosted runner on the home server was the alternative.
- Decision: the live workflow is removed. `make test-live` runs the live test locally, before a change to ingestion is merged. From Phase 5, the daily ingest on the home server and its missed-job alert check the live sources every day.
- Evidence: the 403 above. GitHub advises against self-hosted runners on public repositories, and a runner would be one more service on the home server for a check the daily ingest already makes.
- Revisit when: HEnEx stops blocking GitHub runners, or ingestion changes often enough that a scheduled check before Phase 5 is worth a runner.

### DEC-021: Development window to 2026-06, holdout from 2026-07

- Status: Accepted
- Date: 2026-12-15
- Area: ml
- Context: Phase 3 planned to backtest 2024-2025. Prices are hourly until 2025-09-30 and 15 minute from 2025-10-01, and the market changed over this time.
- Decision: models are built and compared on a development window, 2024-01-01 to 2026-06-30. The delivery days from 2026-07-01 are a holdout that stays unseen until Phase 4 picks a model; `epp backtest` refuses a window that ends after 2026-07-01.
- Evidence: 2024-2025 has only 3 months of 15 minute prices, while this window has 9. Intervals with a price at or below zero are 0.3% in 2024, 3.5% in 2025 and 14.6% in the first half of 2026, so 2025 alone does not represent the current market. Before the holdout was set, yearly price statistics (mean, spread, share at or below zero) were looked at for all of 2026; no forecast has been scored on the holdout.
- Revisit when: the holdout has been used, or the market changes again so that the window no longer represents it.

### DEC-022: More series from ADMIE and HEnEx: requirements, availability, volumes and border flows

- Status: Accepted
- Date: 2026-12-15
- Area: data
- Context: DEC-016 narrowed the inputs to the price, the load forecast and the RES forecast. It did not record that the thesis model also used the ADMIE ISP requirements (mandatory hydro, commissioning, reserves) and the unit availability, nor that the volumes and border flows in the HEnEx results file we already download for the price were left out, nor that the intraday auction prices prepared on an old branch were left out. They were dropped without a decision.
- Decision: add these series. From `ISP1Requirements` (MW, 30 minutes up to 2025-09-30, 15 minutes from 2025-10-01): `admie.mandatory_hydro`, `admie.commissioning`, `admie.reserve_up` and `admie.reserve_down` (FCR + aFRR + mFRR, what the thesis used). From `ISP1UnitAvailabilities` (MW, one value per delivery day): `admie.available_lignite`, `admie.available_gas` and `admie.available_hydro`. From the HEnEx results file, in the resolution of the file: `henex.volume.*` (lignite, natural gas, hydro, RES, Crete conventional, load, storage, other) and `henex.net_import.*` (al, bg, it, mk, tr). Availability is stored per fuel and not per plant, because plants are renamed, opened and closed; a unit that is not in the unit to fuel map fails the file instead of being dropped. Only the versions of the requirements and availability files published before the gate closure (13:00 Athens on D-1) are downloaded: a later version cannot be used for a day-ahead forecast, and the files stay on ADMIE if that ever changes. A row that fits no volume series goes to `henex.volume.other` with a warning, so a new category never breaks the file and is never lost silently.
- Loading: in steps, because nothing shows yet that these series improve the forecast. First 2025-01 to 2026-06, then a comparison of the same model with and without them, then the full history of the series that help. The result is recorded here.
- Not added now: the border capacity (published at 10:00 to 10:05 on D-1, just after the 10:00 issue time), the intraday auction prices, and the SCADA actuals (known only as past values).
- Evidence: the parsers read all 23 sample files from 2020-11 to 2026-12 (both layouts, spring and autumn clock-change days), and the sums of the unit rows equal the file's own "Total System" rows. The HEnEx parser read all 1,893 files of the 2020 to 2025 archives without a failure. The volumes balance (supply + net imports + other = load) within 1 MW in all but 6 files (2020-12-16 v01 and v02, 2020-12-17 v01, 2022-05-31, 2022-07-18, 2023-12-13). Details and publication times are in `docs/data-availability.md`.
- Trial: 10 HEnEx and 12 ADMIE delivery days loaded into a throwaway database before any backfill (both clock changes, the change to 15 minutes, and 2026-12-08 to 10). No bad files, a second run inserted nothing, and the price, load and RES rows equal those of the real database. The first version of the new ADMIE files is known at 10:00 on 97.2% of the days, but the commissioning and the available gas are often revised at about 10:40, after the issue time, so the model sees their first estimate. The 2026 files have batteries (asset `STORAGE`), which the archives up to 2025 do not, so they got their own series. On 2026-12-09 they charged at up to 465 MW around midday and supplied up to 391 MW in the evening (hourly means).
- Result (2026-12-15, DEC-024): in a Ridge model the requirements and the availability show no clear gain, so their full history is not loaded. 2025-01 to 2026-06 stays for the tree models of Phase 4, and the files of the days with no forecast file were added (DEC-023). The HEnEx volumes are loaded in full and may help.
- Revisit when: a model shows that one of these inputs would help, or one of the series not added now would, or the issue time moves.

### DEC-023: Load and RES forecasts from the ISP requirements file, as separate series

- Status: Accepted
- Date: 2026-12-15
- Area: data
- Context: ADMIE has no RES forecast file for 51 delivery days and no load forecast file for 17 (for example RES from 2025-01-16 to 2025-01-29). The `ISP1Requirements` file, which DEC-022 already downloads, holds the same forecasts in its sections `RES Forecast` and `Non-Dispatchable Load Forecast`, and exists for every day from 2020-11-13.
- Decision: store them as the series `admie.res_forecast_isp` (the sum of the unit rows of `RES Forecast`, which is its `Total System` row) and `admie.load_forecast_isp` (the row `Non-Dispatcheble Load` only, without the `Non-Dispatcheble Losses` row, because that row and not the total equals `admie.load_forecast`). They are not written into `admie.load_forecast` or `admie.res_forecast`, and the ingest has no fallback between them: they differ on the repeated autumn hour, and only the versions before the gate closure exist for them. The features choose later which series to use for a day. The two series come first in the series of the category, because the first series tells which files are stored: a rerun fetches the files already loaded once more and writes the new series, and the other rows already exist and insert nothing.
- Evidence: the sums equal the `Total System` row and the load row in the four sample files (both layouts, both clock changes). Compared with the stored forecasts, both series equal the first version of the day in every interval on 2023-06-15, 2025-03-30 and 2025-10-01, and in 96 of 100 intervals on 2025-10-26. The 4 others are the first pass of the repeated hour (00:00Z to 00:45Z): the forecast file has one value per wall-clock quarter-hour, equal to the second pass of the requirements file, while the requirements file has its own value for each pass (load 3860, 3860, 3780, 3780 against 3780, 3750, 3740, 3730 MW).
- Revisit when: the features need a forecast for a day with no forecast file, or the two sources are compared over more days.

### DEC-024: Ridge variants, the missing-input rule, weekly retraining and bands from past errors

- Status: Accepted
- Date: 2026-12-15
- Area: ml
- Context: Phase 3 needs a model that learns, to test retraining, tuning and scaling inside the fold, and to see whether weather, the HEnEx volumes and the ADMIE requirements and availability (DEC-022) improve the forecast issued at 10:00 Athens on D-1.
- Decision: Ridge in seven variants (`ridge`, `ridge_long`, `ridge_weather`, `ridge_henex`, `ridge_requirements`, `ridge_availability`, `ridge_full`), one scikit-learn pipeline (scaler and Ridge) per Brussels hour, price in EUR/MWh untransformed. Missing inputs: a feature that is not known is NaN, never filled. A training day with a NaN feature or an incomplete target is dropped, and fewer than 90 complete training days raises an error. A forecast day with a NaN feature of its variant gets the EPF naive forecast and is counted as a fallback day. Retraining is weekly, in blocks of 7 days. One penalty for all hours is chosen before each block from 0.1 to 10000 by MAE on the 28 days before the block, fitted on the days before those 28, then the model is refitted on all training days; the block is never used. The target of day T is the price known at the issue time of T+1. The load and RES forecast of a day come from the forecast file, and from the copy in the ISP requirements file only for a day and series that have no forecast file known at the issue time. P10 and P90 of every model, baselines included, are its forecast plus the 10% and 90% quantiles of its own errors (actual minus forecast) over the 56 days before the day, pooled per Brussels hour.
- Evidence: three real backtests, each up to 2026-06-30, in `docs/backtests/`. MAE in EUR/MWh.
  - `phase-3-ridge.md`, 912 days from 2024-01-01: EPF naive 23.42, `ridge` 19.35 (rMAE 0.826, p < 0.001), `ridge_long` 20.49 (worse than `ridge`, p < 0.001), `ridge_henex` 19.13 (no clear difference to `ridge`, p = 0.073). 6 fallback days, all with no load or RES forecast published by 10:00.
  - `phase-3-ridge-weather.md`, 456 days from 2025-04-01, when the weather variant has as many training days as `ridge`: `ridge` 19.23, `ridge_weather` 19.19 (p = 0.665).
  - `phase-3-ridge-variants.md`, 181 days from 2026-01-01, all variants with 362 or more training days except that `ridge_long` has more: `ridge` 20.59, `ridge_henex` 19.94 (p = 0.006), `ridge_full` 20.24 (p = 0.208), `ridge_availability` 20.55 (p = 0.823), `ridge_weather` 20.57 (p = 0.828), `ridge_requirements` 20.74 (p = 0.219), `ridge_long` 21.91.
  - Coverage of P10 to P90 is 77% to 78% for a target of 80%.
  - Caution on `ridge_henex`: storage was left out after its first days in April 2026 were seen to spoil the forecasts of 10 and 11 April, and this is one of six comparisons on the same days. Before that change the difference was not clear (20.39, p = 0.513). The holdout decides.
- Result: `ridge` is the reference model. `ridge_henex` stays a candidate. `ridge_long` is not used further.
- Revisit when: the backtest shows a variant that does not help, a penalty grid that is at its edge, or bands that cover far from 80%.

### DEC-025: Phase 4 models: DDNN instead of the LSTM, TabPFN-2 and Chronos-2 as pretrained models

- Status: Accepted
- Date: 2026-12-15
- Area: ml
- Context: the plan listed an LSTM and one pretrained foundation model (Chronos-2 as first candidate) for Phase 4, and DEC-003 lists Ridge, KNN, XGBoost and LSTM as the models to rebuild. The plan has no reason for KNN besides recreating the thesis model.
- Decision: Phase 4 builds LEAR, XGBoost and LightGBM, a DDNN (a feed-forward network that outputs a full price distribution) instead of the LSTM, two pretrained models (TabPFN-2 and Chronos-2) instead of one, and an average of the best models. KNN is dropped. torch uses the GPU build for local training and the CPU build in CI.
- Evidence: arXiv 2609.00089, Germany 2021 to 2025, hourly MAE: TabPFN-3 12.59, TabPFN-2 12.62, DDNN 14.58, LEAR 15.93, Chronos-2 16.13, TimesFM 2.5 18.79. TabPFN is better than both benchmarks at the 1% level in Germany, Poland and Spain. arXiv 2605.17045, Belgium day-ahead 2024: Chronos-2 with covariates 12.43, LEAR 13.74. arXiv 2608.17091 reports degraded results for the LSTM. No study read covers Greece or a 15-minute day-ahead market, so our backtest decides. The TabPFN-3 and TimesFM 3.0 weights are non-commercial. The TabPFN-2 and Chronos-2 licences must be checked again when they are added.
- Revisit when: our backtest disagrees.

### DEC-026: LEAR as the benchmark: one Lasso per quarter-hour on hourly lags, with the asinh transform

- Status: Accepted
- Date: 2026-12-15
- Area: ml
- Context: Phase 4 needs a benchmark that is known to work on day-ahead prices, to judge the other models by (Lago et al. 2021 describe LEAR). DEC-024 gave the walk-forward, the missing-input rule and the bands, and they should hold for it unchanged.
- Decision: `lear` (730 training days) and `lear_short` (365). One training row per delivery day with 247 inputs, the hourly means over the 24 Brussels hours of the price of D-1, D-2, D-3 and D-7, the load forecast and the RES forecast of D, D-1 and D-7, and 7 weekday dummies. Each forecast is the latest version known at the issue time of D, with the ISP copy only for a day that has no forecast file known (DEC-023, the same rule as the Ridge features). One model per quarter-hour slot of the day (96), on the price of that slot. Prices, loads and RES forecasts (the target too) are centred on the median, divided by the MAD scaled by 1 / 0.6745, then asinh; the dummies are left as they are; a column with MAD 0 is centred only. The median and MAD are fitted on the training rows only. The penalty is chosen by AIC with `LassoLarsIC` on the training rows, then a `Lasso` with that penalty (at most 2500 iterations, as in the reference implementation) is fitted, with no validation window. The slots that train on the same days (all but those around a clock change) share the transformed inputs, their Gram matrix and the least squares fit that gives the noise variance of the AIC, and run on one BLAS thread, which takes a block of 730 days from about 14 s to about 3.5 s on generated data with the same penalties and forecasts. A missing input makes the day incomplete (not a training day, EPF naive forecast, counted), and fewer than 300 complete training days raises `TooFewTrainingDaysError`, because the AIC needs more days than the 247 inputs. The blocks of 7 days, the training window ending on W-1, the fallback and the bands are those of DEC-024, and the report shows the mean number of inputs kept per slot model.
- Evidence: `docs/backtests/phase-4-lear.md`, 912 days from 2024-01-01 to 2026-06-30, MAE in EUR/MWh: EPF naive 23.42, `ridge` 19.35, `ridge_henex` 19.13, `lear` 18.51, `lear_short` 18.53. Both LEAR variants are better than `ridge` (p = 0.002 and p < 0.001). Per year, `lear` against `lear_short`: 19.08 and 18.48 in 2024, 17.45 and 17.94 in 2025, 19.50 and 19.81 in the first half of 2026, so neither training window is clearly better (p = 0.92). 6 fallback days, as for Ridge. The band of `lear` holds 78.4% of the prices. A slot model keeps 60 of the 247 inputs on average. One variant takes about 15 minutes for this window.
- Also seen, computed from the same forecasts and not built yet: the plain average of `lear` and `ridge_henex` scores 17.96, better than either alone (p < 0.001), which supports the average of the best models in DEC-025.
- Revisit when: the backtest shows that LEAR does not beat the EPF naive and the best Ridge, that the AIC keeps almost all inputs or almost none, or that a validation window for the penalty would help.

### DEC-027: What a backtest run records, and a data cut-off instead of data versioning

- Status: Accepted
- Date: 2026-12-15
- Area: ml
- Context: DEC-015 put run tracking in Postgres. The first runs needed it: the observations are append-only and an ingest can run while a backtest reads, so two runs of the same variant on the same window can read different data, and a change of code is just as invisible.
- Decision: every `epp backtest` run is recorded in `backtest_run` with the git SHA and whether the working tree had changes, the SHA-256 of `uv.lock`, the data cut-off, a hash of the data, the window, the duration, the peak memory (`ru_maxrss` of the process) and the name of the report folder, plus one `backtest_score` row per model and scope (the scores of the report, the pinball loss and coverage where the report has them) and one `backtest_model` row per model with its spec as jsonb (kind and every setting, so a changed spec shows). Rows are only inserted, in the transaction that writes the report, so a failed write leaves nothing and the report starts with the run id. A run that cannot read its git state is not recorded and not computed. The data hash covers the input frame with the features and the target, the baselines and the actual prices. The data cut-off is `retrieved_at <= T` on every read of model inputs and prices (`Snapshot`), default the start of the run, and the actual prices are read as of the cut-off as well. The observations are already bitemporal and append-only, so a cut-off on `retrieved_at` gives the state of the data at T, and a rerun with the same T reads the same values: no data versioning tool is needed, and no copy of the data. It does not cover rows removed or edited by hand: the data hash would show them as another hash for the same cut-off. EXPLAIN on generated data (467,810 rows) shows the same plan with and without the filter for the price series (bitmap scan on the primary key, then the join filter), the filter only added to the scan.
- Evidence: on 2026-12-15 the same variant scored 20.35 and 20.39 on the same window hours apart, after both the data and the code had changed, and nothing recorded which. The integration tests show that a vintage retrieved after the cut-off changes no forecast and no score, and that a rerun with the old cut-off after new data arrived has the same data hash and the same scores.
- Revisit when: a run must be repeatable on data that was deleted or edited, or the filter on `retrieved_at` makes the reads slow on the real table (an index on it would be the first thing to try).

### DEC-028: XGBoost and LightGBM: one model for all quarter-hours, absolute error, the number of trees by early stopping

- Status: Accepted
- Date: 2026-12-16
- Area: ml
- Context: DEC-025 puts XGBoost and LightGBM in Phase 4 next to LEAR. They need to be compared with Ridge and LEAR on the same days, with the same blocks, the same missing-input rule and the same bands, and without a tuning framework: every search over settings is another way to overfit the development window.
- Decision: `xgboost`, `lightgbm` (group `base`), `xgboost_henex`, `lightgbm_henex` (`base` and `henex`) and `xgboost_full`, `lightgbm_full` (the groups of `ridge_full`), all trained on 730 days, like `lear`. One model for all quarter-hours, unlike Ridge and LEAR: its inputs are the group columns and the slot of the day as a number, so the slots share what they learn (70,080 rows for 730 days). The target is the price in EUR/MWh, not transformed, and the objective is the absolute error in both libraries (`reg:absoluteerror`, `l1`), because the MAE is the score. The settings are constants of `models/trees.py`, set once and not tuned on any result: learning rate 0.05, 31 leaves, at least 100 rows in a leaf, 80% of the rows and 80% of the columns for each tree, seed 0, 4 threads, and for LightGBM `deterministic` and `force_row_wise`. Only the number of trees is chosen before each block: fit on the complete training days up to 28 days before the block, stop when the MAE on those 28 days has not improved for 50 trees (at most 2000), then refit on all training days with the best number. Nothing of the block is used, and a test that lets the block into the training days fails. The blocks of 7 days, the training window ending on W-1, the 90 complete days and one in the last 28, the EPF naive fallback and the P10 and P90 bands from the model's own errors are those of DEC-024, and `lear` and the tree models are tested against each other as well as against `ridge`. The report shows the minimum, the median and the maximum number of trees per model, so a search that reaches 2000 shows. Native quantile objectives are not built, so the bands stay comparable. The XGBoost dependency is `xgboost-cpu` (the same release 3.4.1, 5.8 MB), because `xgboost` on Linux needs the CUDA library `nvidia-nccl-cu13` (207 MB) that a CPU job never uses; LightGBM needs the OpenMP runtime (`libgomp1`) of the system on Linux.
- Evidence: `docs/backtests/phase-4-trees.md`, 912 days from 2024-01-01 to 2026-06-30, MAE in EUR/MWh: EPF naive 23.42, `ridge` 19.35, `ridge_henex` 19.13, `lear` 18.51, `xgboost` 18.31, `lightgbm` 18.31, `xgboost_henex` 17.85, `lightgbm_henex` 17.81. On the price and the two ADMIE forecasts alone the tree models are not clearly better than `lear` (p = 0.37 and 0.40); with the HEnEx volumes they are (p = 0.003 for both), and the volumes help each library (p < 0.001, computed from the same forecasts). `docs/backtests/phase-4-trees-2026.md`, 181 days from 2026-01-01: `lear` 19.48, `xgboost` 18.86, `lightgbm` 19.23, `xgboost_full` 18.26, `lightgbm_full` 18.15. The full inputs help LightGBM (p < 0.001) and probably XGBoost (p = 0.055), with fewer training days (median 456 against 726). The bands are the weak side: the pinball loss is 4.83 to 4.97 against 4.77 for `lear`, with 77% to 78% coverage. The number of trees varies a lot (median 140 to 230, at most 1771) and never reaches 2000.
- Also seen, computed from the same forecasts and not built yet: the average of `lear`, `xgboost_henex` and `lightgbm_henex` scores 17.15 on the 912 days, better than each of them (p < 0.001 against `lear` and `xgboost_henex`).
- Revisit when: a tree model does not beat `lear` and `ridge_henex` in the backtest, the number of trees often reaches 2000, the bands of a tree model cover far from 80%, or one block takes too long for the nightly retrain.

### DEC-029: DDNN: one network for the whole day, a Johnson SU distribution per quarter-hour, an ensemble of 4

- Status: Accepted
- Date: 2026-12-16
- Area: ml
- Context: DEC-025 puts a DDNN (a feed-forward network that outputs a full price distribution) in Phase 4 instead of the LSTM. It needs the same walk-forward, missing-input rule and comparison as the other models, no tuning framework, and a torch install that does not weigh down CI.
- Decision: `ddnn` (730 training days) and `ddnn_long` (1460). One training row per delivery day with the 247 inputs of LEAR and the same complete-day rule, fallback and minimum of 300 days; the inputs and the target are scaled as LEAR does, with the code now shared in `models/scaling.py` (median, scaled MAD, asinh, per column and for the target per slot, on the training days only; the median skips the NaN of a slot that a short day does not have). One network for all 96 slots: batch norm on the input, two hidden layers of 256 softplus units, dropout 0.1, and for each slot the four parameters of a Johnson SU distribution in the transformed price (scale and tail weight are softplus plus a floor of 0.01, so they stay positive and the loss stays finite). The loss is the negative log likelihood over the slots a day has: a spring day has 92, and the repeated autumn hour counts once with the mean of its two prices, as for LEAR. Adam at 1e-3, batch 32, gradient norm clipped at 1, at most 1500 epochs, early stopping with patience 50 on a random 20% of the training days (the seed of each member draws them), best weights restored. 4 members with the seeds 0 to 3. Nothing of the block is used, and a test that lets the block into the training days fails. A loss that is not finite stops the run with `TrainingDivergedError`, and so does a forecast that is not finite. The forecast averages the members' quantiles at 10%, 50% and 90% (closed form: location + scale * sinh((z - skewness) / tail weight)), then transforms them back, which is monotone, so the three never cross. The point forecast is the median because the score is the MAE. The P10 and P90 are the model's own: `add_bands` uses them, and past errors for the models that have none (DEC-024), and a fallback day gets the band that the EPF naive forecast would get. The report lists the models with their own band and shows the minimum, the median and the maximum of the epochs of the weights kept (the best epoch of each member, averaged over the 4), so a training that reaches 1500 shows. All settings are constants of `models/ddnn.py` set once and not tuned on any result, and `backtest_model` records them with the seeds and the device. Runs repeat on the same device and thread count: seeds, 4 threads and torch's deterministic algorithms. torch is two conflicting dependency groups (`deep-cpu` from the PyTorch CPU index, `deep-gpu` from the CUDA 13.2 index, torch 2.15.0), `make setup` installs the CPU one, `make setup TORCH=gpu` the other, and every make recipe syncs to the same groups so no recipe swaps the build. Nothing outside `models/ddnn_net.py` imports torch.
- Device: one block of 730 generated days with 4 members and a fixed 100 epochs each (400 epochs), torch 2.15.0, 4 CPU threads, on an RTX 4070 Ti that another process was also using and a CPU at load 16 (three rounds, so the timings are noisy): CPU 16.9, 18.5 and 13.2 s; GPU with deterministic algorithms 87.9, 80.1, 81.3 and 75.8 s; GPU without them 69.5, 61.7 and 29.1 s. The GPU is 4 to 6 times slower than the CPU for this network (18 steps of 32 days per epoch: the time goes to launching small kernels), so the CPU is the default (`EPP_DDNN_DEVICE`, `cpu` or `cuda`). GPU memory: 43 MB allocated at the peak (46 MB reserved) plus the CUDA context; the process used 630 MB (CPU) and 1.7 GB (GPU) of resident memory. Deterministic algorithms cost more than half again on the GPU in these runs, but they are kept: the same seeds gave the same epochs and the same forecast in each run on one device. Sizes of the locked wheels on Linux x86_64: the CPU build 210 MB (torch 209.5 MB), the GPU build about 3.0 GB (torch 539 MB and the NVIDIA libraries, 2.8 GiB downloaded).
- Evidence: `docs/backtests/phase-4-ddnn.md`, 912 days from 2024-01-01 to 2026-06-30, MAE in EUR/MWh: EPF naive 23.42, `ridge` 19.35, `lear` 18.51, `ddnn` 18.56, `ddnn_long` 18.67. The DDNN beats `ridge` (p = 0.006) and not `lear` (p = 0.79), and a longer window does not help (p = 0.58 against `ddnn`, computed from the same forecasts). On the same days `lightgbm_henex` scores 17.81 and is better than `ddnn` (p = 0.005). Its own band has a lower pinball loss than the one of `lear` (4.58 against 4.77) with 77.7% coverage, 74.1% from 2025-10-01. The epochs kept are 25 to 89, far from 1500. Adding it to the average of `lear`, `xgboost_henex` and `lightgbm_henex` gives no clear gain (17.08 against 17.15, p = 0.24). So the DDNN stays as a scored comparison and is not a candidate for production; it gets no tuning.
- Revisit when: the DDNN does not beat `lear` in the backtest, its epochs often reach 1500, its band covers far from 80%, or one block takes too long for the nightly retrain.

### DEC-030: Chronos-2 as a pretrained model: no fine-tuning, 84 days of context, the weights pinned to a commit

- Status: Accepted
- Date: 2026-12-16
- Area: ml
- Context: DEC-025 puts two pretrained models in Phase 4. A trial outside the repository (its own folder and virtual environment, nothing committed) ran Chronos-2 on Python 3.15 and TabPFN-2 on the same days. Chronos-2 forecasts a whole day at once from a long context, takes covariates, and returns quantiles, so it fits the walk-forward and the own bands of the DDNN (DEC-029) with little code.
- Decision: `chronos`, one variant, in `models/chronos.py`. It is used as it is: no fine-tuning, no training, nothing fitted in a fold. For each delivery day D the model gets the price of the 8064 quarter-hours (84 days) that end at the last quarter-hour before D (counted in rows of the frame, so exact over a clock change), the `base` columns without the `price_*` ones (it sees the prices itself) as past covariates over the same quarter-hours and as known covariates for D, and returns the 10%, 50% and 90% quantiles of the 92 to 100 quarter-hours of D. They are sorted so they never cross. The median is the forecast, the other two are its band (`chronos_p10`, `chronos_p90`, like the DDNN, and a fallback day gets the band of the EPF naive forecast). It runs once per day. A day whose own covariates are missing falls back to the EPF naive forecast like every model. A missing price or covariate in the context is passed as NaN: Chronos-2 builds its mask from the NaN values and ignores them, so nothing is filled in and the choice cannot leak. The history a block needs is 85 days, not 84: 84 days hold only 8060 quarter-hours around the spring clock change, and fewer than 8064 rows before a block is a `TooFewTrainingDaysError`. The walk-forward gets no new rule: `chronos` has no fit (`_chronos_fitter`), the blocks, the fallback and the bands are those of the other models, and it has no row in the training-days table. The weights are `amazon/chronos-2` at the commit `95a9710e2596287d08352589f42634fa5abdf0a7`, the one that added them on 2025-10-30 (the later commits only change the model card), in float32. The code (`chronos-forecasting` 3.0.0) and the weights are Apache-2.0 (the model card says `apache-2.0`), the weights need no account, no token and no accepted terms, and the package is in the `deep-cpu` and `deep-gpu` groups with torch. They are downloaded to `EPP_DATA_DIR/huggingface` the first time `chronos` is scored (about 456 MiB, the only download that is not from a data source), with the hub's telemetry off and without a token. With the file in the folder the loader sends no request at all, so a run is offline afterwards. The device is the setting of the pretrained models, `EPP_PRETRAINED_DEVICE` (default `cpu`), apart from `EPP_DDNN_DEVICE`: the DDNN is faster on the CPU (DEC-029) and Chronos-2 is much faster on a GPU. `backtest_model` records the weights, the commit, the licence, the package version, the context length, the dtype and the device, and the report says which weights a `chronos` score comes from. The weights were published on 2025-10-30 and may have seen the prices before that, so the scores have a scope "from 2025-11-01" for all models: only those days are certain to be unseen by Chronos-2. The leakage test has `chronos` (with a fake pipeline that depends on all its inputs): a change published after the issue time changes nothing, and a change of the day before, of a price a month before, or of the known or past covariates changes the forecast.
- TabPFN-2: tried outside the repository first, on the same days and the same inputs, then built (DEC-031). Scores of the trial with a year of context, MAE: 16.32 on the 912 days and 15.57 from 2025-11-01, with every input of `ridge_full`; 17.27 and 17.08 with the `base` inputs that `chronos` has.
- Evidence: `docs/backtests/phase-4-chronos.md`, MAE in EUR/MWh. On the 242 days from 2025-11-01, which the weights cannot have seen: EPF naive 24.31, `ridge` 20.08, `lear` 18.69, `lightgbm_henex` 17.83, `chronos` 16.58. On all 912 days from 2024-01-01: 23.42, 19.35, 18.51, 17.81 and 16.70, better than `lear` (p < 0.001). Computed from the same forecasts, on the unseen days it is also better than `lightgbm_henex` (p < 0.001) and than the average of `lear`, `xgboost_henex` and `lightgbm_henex` (17.32, p = 0.021). Its own band has the lowest pinball loss (4.21 against 4.60 for `lear`) and covers 82.0%. It does not need the seen days to win: its lead over `lear` is 2.1 there and 1.8 on all days. It reads the newest prices every day, while the trained models are refitted once a week; how much of the lead comes from that is not measured.
- Revisit when: `chronos` does not beat `lear` and the best Ridge in the scope "from 2025-11-01", its band covers far from 80%, one block of 7 days takes too long on the machine that retrains (the GPU is much faster than the CPU), or a newer commit of the weights is wanted (then a new pinned commit and a new row in the report).

### DEC-031: TabPFN-2 as a pretrained model: a year of rows as context, only the version 2 weights, scikit-learn pinned below 1.10

- Status: Accepted
- Date: 2026-12-18
- Area: ml
- Context: DEC-025 puts two pretrained models in Phase 4, and DEC-030 built the first. The trial outside the repository (DEC-030) scored TabPFN-2 with a year of context below `chronos` with the `base` inputs and above it with every input of `ridge_full`, and the average of the two below both. TabPFN-2 predicts the rows of a table from the other rows in one pass, so it needs no training and fits the walk-forward like `chronos`.
- Decision: `tabpfn` (the `base` group, the inputs `chronos` has) and `tabpfn_full` (the groups of `ridge_full`: base, weather, HEnEx volumes, requirements and availability), in `models/tabpfn.py`. Not trained and not fine-tuned. For each delivery day D the context is the rows of the 365 days before D, one quarter-hour per hour with the offset rotating by one quarter-hour a day, so every slot is covered over four days (8760 rows, at most 10,000, the newest). A row has the columns of its groups, the prices included, and the slot as a number; a row without a price is left out, a missing input is passed as NaN. The model returns the 10%, 50% and 90% quantiles of every quarter-hour of D, sorted: the median is the forecast and the other two are its own band, like the DDNN and `chronos`. It runs once per day, so it sees the newest prices every day. A day whose own inputs are missing falls back to the EPF naive forecast, and fewer than 90 complete days in the 365 before a block is a `TooFewTrainingDaysError`, as for Ridge. Only the TabPFN version 2 weights are used: `Prior-Labs/TabPFN-v2-reg` at the commit `02a44705ff7790b50cded404bc59adb94da456a1`, the file `tabpfn-v2-regressor.ckpt`, published on 2025-01-05, checked against its SHA-256 on every load, under the Prior Labs License 1.1 (Apache-2.0 with an attribution clause, so the README says "Built with PriorLabs-TabPFN"). The later versions are non-commercial and ask for a licence acceptance in a browser, and the package alone would download an unpinned file, so the loader downloads the pinned file itself (no token, telemetry off) and fails with `TabpfnWeightsError` if the package would load another. The seed is 0, the device is `EPP_PRETRAINED_DEVICE`, shared with `chronos` (DEC-030), and `backtest_model` records the weights, the checksum, the licence, the package version, the context and the device. `tabpfn` 10.4.0 imports a function that scikit-learn 1.10 removed, so `pyproject.toml` pins `scikit-learn>=1.9.1,<1.10` for the whole project; `ridge`, `lear` and `chronos` gave exactly the same forecasts on the 912 days with scikit-learn 1.9.1 (run 5) as with 1.10.0 (run 3, `phase-4-chronos.md`). The model card does not state the training data, so as for `chronos` only the days from 2025-11-01 are certain to be unseen. The walk-forward logs each finished block of 7 days with the time left, because a pretrained model takes about a minute per block on a GPU.
- Evidence: `docs/backtests/phase-4-tabpfn.md` (912 days from 2024-01-01) and `docs/backtests/phase-4-tabpfn-2026.md` (181 days from 2026-01-01; `tabpfn_full` needs a year of weather, which starts on 2024-03-14, and the requirements and availability as ingested), MAE in EUR/MWh. On the 912 days `tabpfn` scores 17.26 (17.04 from 2025-11-01), against 16.70 (16.58) for `chronos` and 18.51 (18.69) for `lear`: better than `lear` (p < 0.001), worse than `chronos` on all days (p = 0.019) and not clearly different on the unseen days (p = 0.21), the same as the trial (17.27). In 2026 `tabpfn_full` scores 16.05 against 17.16 for `chronos`, 17.54 for `tabpfn` and 18.15 for `lightgbm_full`, better than each (p < 0.001), and its own band has the lowest pinball loss (3.88 against 4.39 for `chronos`) with 77.6% coverage; the band of `tabpfn` covers only 73.7% to 74.9%. Computed from the same forecasts, the mean of `chronos` and `tabpfn` scores 15.92 on the 912 days (15.70 from 2025-11-01), better than `chronos` (p < 0.001), and the mean of `chronos` and `tabpfn_full` scores 15.83 in 2026, better than `chronos` (p < 0.001) but not clearly better than `tabpfn_full` alone (p = 0.17). The variant with every input and the year of context were chosen in the trial, which included 2026, so the 2026 lead of `tabpfn_full` is not free of selection; the live scores and the holdout settle it. Like `chronos` it reads the newest prices every day while the trained models are refitted weekly. One block of 7 days of `tabpfn_full` took about 63 s on an RTX 4070 Ti.
- Revisit when: `tabpfn_full` does not beat `chronos` in the scope "from 2025-11-01" once it covers enough days, its band covers far from 80%, a newer `tabpfn` supports scikit-learn 1.10 (then lift the pin), or the version 2 weights are no longer available at the pinned commit.

### DEC-032: The equal-weight average of the two pretrained models

- Status: Accepted
- Date: 2026-12-22
- Area: ml
- Context: DEC-025 ends the model comparison with an average of the best models. The two best are the pretrained ones (DEC-030, DEC-031), and the mean of their forecasts, computed outside the run, scored below either.
- Decision: `average` is the mean of `chronos` and `tabpfn`, and `average_full` the mean of `chronos` and `tabpfn_full`, in `models/average.py`. The weights are equal and nothing is fitted, so there is no weight to tune on a result. The P10, P50 and P90 are each the mean of the members' (a quantile average, not a mixture of the two distributions), so they stay in order. On a day when a member fell back to the EPF naive forecast only the members that did not are used, and when none is left the forecast is the EPF naive one with its band. An average is made from the forecasts of its members in the same run, so asking for it also runs and scores them, and the report tests each average against each of its members. `backtest_model` records the members. The trained models are not in it: only the pair that was tested outside the run is built.
- Evidence: `docs/backtests/phase-4-average.md` (run 8, 912 days from 2024-01-01) and `docs/backtests/phase-4-average-2026.md` (run 7, 181 days from 2026-01-01, the window of `tabpfn_full`), MAE in EUR/MWh. On the 912 days `average` scores 15.92 against 16.70 for `chronos`, 17.26 for `tabpfn` and 18.51 for `lear`, better than each (p < 0.001), and it is the lowest in every year; from 2025-11-01, the days the `chronos` weights cannot have seen, it scores 15.71 against 16.58 and 17.04. Its band has the lowest pinball loss (3.83 against 4.18 and 4.12) and covers 81.8%, against 80.1% for `chronos` and 74.9% for `tabpfn`. In 2026 `average_full` scores 15.82 against 17.16 for `chronos` (p < 0.001) and 16.05 for `tabpfn_full`, which is not a clear difference (p = 0.16). Its pinball loss equals that of `tabpfn_full` (3.88) and its band covers 82.5% against 77.6%. The pairs were chosen on the same development window that scores them, and the inputs of `tabpfn_full` in a trial that included 2026, so the leads are not free of selection; the holdout and the live scores settle them.
- Revisit when: `tabpfn_full` alone is as good as `average_full` on the live scores (then `chronos` can be dropped), a new model comes close to the two members, or the coverage of the averaged band moves far from 80%.

### DEC-033: ty instead of mypy, with every rule as an error

- Status: Accepted
- Date: 2026-12-28
- Area: engineering
- Context: the code was checked by mypy in strict mode. The Rust type checkers are much faster, and Astral, which already makes our uv and ruff, declared ty stable in December 2026.
- Decision: ty checks `src`, `tests` and `scripts` with all rules as errors. `truthiness-test-of-none-union` is off, because `if value:` on an optional string or dict is intended here. ty does not ask for annotations, so ruff's `ANN` rules do; `ANN401` is off, because strict mypy allowed an explicit `Any` too. A suppression names its rule (`# ty: ignore[rule]`). `types-requests` is gone, because requests ships its own types.
- Evidence: measured on this code from scratch on a busy PC: ty 1.5.0 0.31 s, Pyrefly 1.5.3 0.64 s, basedpyright 1.40.3 30 s, mypy 2.4.1 36 s (about 1 s with a warm cache). ty and mypy reported all six planted type errors, Pyrefly five. ty and mypy reported an `Any` returned as another type, Pyrefly did not. ty missed one planted unused suppression. On code that mypy passed, ty had 54 findings; none was a defect at runtime. The pydantic plugin of mypy has no counterpart here, and ty still reported an unknown setting.
- Revisit when: ty misses a class of error that reaches `main`, or an upgrade of ty makes it report correct code often.
- Follow-up (2026-12-28): `ANN401` is on and the code has no explicit `Any`, so the sentence of the decision about `ANN401` no longer holds. Raw JSON is `object` and narrowed where it is read, records are `dict[str, object]` or a `TypedDict`, and a database row is psycopg's `TupleRow` (its own tuple of `Any`, because the type of a row of an SQL string is not known).

### DEC-034: scikit-learn without an upper bound again, with tabpfn 10.5 and torch 2.16

- Status: Accepted
- Date: 2026-12-28
- Area: ml
- Context: DEC-031 pinned scikit-learn below 1.10 because `tabpfn` 10.4 imports a function that 1.10 removed. `tabpfn` 10.5.0 needs only scikit-learn 1.2 or later. The same upgrade brings scikit-learn 1.10.0, torch 2.16 and holidays 0.111, so the forecasts had to be compared with the recorded ones.
- Decision: `pyproject.toml` asks for `scikit-learn>=1.10.0` with no upper bound, and `uv.lock` holds the version. The pin of DEC-031 is lifted; the rest of DEC-031 stands.
- Evidence: two reruns on the GPU with the data cut-off of the recorded runs, 42 days each (2024-01-01 to 2024-02-11 and 2026-01-01 to 2026-02-11), compared interval by interval. The baselines, `ridge` (2026 only), `lear`, `lightgbm`, `xgboost` (2024), `lightgbm_full` (2026) and `chronos`, bands included, are identical. `ddnn` differs by at most 0.00005 EUR/MWh. `tabpfn`, `tabpfn_full` and both averages changed: at most 0.23 EUR/MWh for `tabpfn` (MAE 11.6800 to 11.6773, Diebold-Mariano p 0.01), 0.29 for `tabpfn_full` (13.3243 to 13.3234, p 0.46), 0.11 for `average` (10.3358 to 10.3343) and 0.15 for `average_full` (13.2302 to 13.2298); the bands of `tabpfn_full` moved by at most 0.55. So a rerun of a model with TabPFN-2 in it after the upgrade no longer reproduces the recorded runs (5 to 8) to the last digit, and no model is worse. The change of TabPFN-2 comes from torch and its CUDA libraries: on the inputs of `tabpfn_full` for the 7 days from 2026-02-05, torch 2.16 alone (with `tabpfn` 10.4.0 and scikit-learn 1.9.1) gives exactly the new forecasts, and `tabpfn` 10.5.0 alone (with torch 2.15 and scikit-learn 1.9.1) exactly the old ones. CPU forecasts were not compared.
- Revisit when: `tabpfn` stops working with a newer scikit-learn (the lock then holds the last version that works, and the real-weight test shows it), or an upgrade moves a forecast by more than rounding.

### DEC-035: The website: Vite and strict TypeScript without a framework, D3 modules for the chart, schemas checked in the browser

- Status: Accepted
- Date: 2026-12-28
- Area: frontend
- Context: DEC-014 makes the site static, reading only exported JSON, and Phase 7 serves it with the header `Content-Security-Policy: default-src 'self'`. It is one page with one chart and four JSON files. The first design, a column of bordered sections with a select and a range slider, was rejected by the maintainer: it did not answer when power is cheap.
- Decision: Vite builds it, with relative paths and no inlined assets. TypeScript is strict and typescript-eslint uses its strict type-checked rules. There is no UI framework. The chart is SVG that the page styles itself, with `d3-scale`, `d3-shape` and `d3-array` for scales, ticks, paths and statistics; it is one `role="slider"` for keyboard, pointer and touch, with a table for the same values. The first screen states the cheapest and most expensive hours of the chosen day, computed from the P50 values. Cheap hours are those whose mean is within 7.5 EUR/MWh (0.75 c/kWh, one constant) of the cheapest hour; the longest unbroken stretch of them that holds the lowest quarter-hour is named (the longest of all if none does, the first if equal), with its mean, and the same for expensive hours. A day whose hours differ by no more than twice that is called about the same all day. With 5 EUR/MWh, a single negative quarter-hour in a fixture set the bar so low that a flat 0.5 c/kWh hour cut a near-zero midday in two. The page shows prices in cents per kWh, with EUR/MWh beside them. The leaderboard shows the best five models, LEAR, the EPF naive rule and the model in use as bars, under readable names from one map in the page (a model not in it keeps its own name); every model is in the table. The typeface is self-hosted (Bricolage Grotesque, OFL 1.1, from `@fontsource-variable`). The JSON Schemas in `schemas/` are the contract with the future `epp export`. A forecast day carries `issued_at` (the information cut-off, 10:00 Athens on the day before), `made_at` (when it was stored) and `live` (stored before the day's prices were published), and a day that is not live is labelled as made afterwards, so that no forecast passes as made in advance; the page checks each file against its schema with `@cfworker/json-schema` and shows a message in the section of a file that is missing or wrong. The actual price is optional in the schema, because whether it may be published is open. Vitest covers the logic and the invented fixtures, and Playwright loads the built site under the production header at desktop and phone width and fails on a console error, a policy violation or a request to another host. TypeScript stays on 6.0 until typescript-eslint supports a later one.
- Evidence: a trial on 2026-12-28 drew the 92 point negative price day with four libraries under the policy. D3 modules, uPlot 1.6.32 and Chart.js 4.6.4 raised no violation; ECharts 6.1.0 with its SVG renderer raised about 100 inline style violations. The trial bundles were 22 kB (D3), 30 kB (uPlot), 83 kB (Chart.js) and 182 kB (ECharts) gzipped. uPlot and Chart.js draw on a canvas, so the labels and the two themes would be code against their drawing hooks, and D3 gives SVG that CSS styles. The policy blocks `eval` and inline styles. Ajv needs `eval` in the browser unless its validators are compiled ahead of time (ajv.js.org/security.html), and `@cfworker/json-schema` does not. Vite's guide names `build.assetsInlineLimit: 0` as the way to avoid `data:` in the policy (vite.dev/guide/features.html). typescript-eslint 8.77.0 requires `typescript <6.1.0`. The built script is 84 kB, 27 kB gzipped. Sites looked at for the design: Octopus Agile's portal (day buttons), AgilePredict (the band and the cheapest slot as figures), grid.iamkate.com (large figures, help on demand), yr.no (the chart as the main object) and tibber.com (a full colour field, large type).
- Revisit when: the page gets several views with shared state, the chart needs zoom or several series, or the production static server exists (then run the smoke test against it, so the header is defined once).

### DEC-036: WCAG 2.2 level AA is the accessibility target of the website

- Status: Accepted
- Date: 2026-12-28
- Area: frontend
- Context: the site is a public page with a chart and tables.
- Decision: aim for WCAG 2.2 level AA: text contrast of 4.5:1, graphics of 3:1, no sideways page scroll at 320 px, keyboard access, a table as the alternative to the chart, and nothing told by colour alone (the actual price is dashed, a fallback day is striped and named). The smoke test runs an axe scan in light and dark. It is a target, not a claim of conformance.
- Evidence: WCAG 2.2 (w3.org/TR/WCAG22), criteria 1.4.3, 1.4.10 and 1.4.11. The smoke test finds no axe violation for the WCAG A and AA rules, with every disclosure open, at desktop and phone width, and checks the chart by keyboard and the page at 320 px. No screen reader was used.
- Revisit when: before the site goes public: check the page with a screen reader.

### DEC-037: The daily forecast reuses the backtest code, for models that need no fit

- Status: Accepted
- Date: 2026-12-28
- Area: ml
- Context: the daily forecast must be the number the backtest measured, and the production candidates need no training (DEC-030, DEC-031, DEC-032).
- Decision: `epp forecast` calls `compute_forecasts(..., live=True)` and supports `chronos`, `tabpfn`, `tabpfn_full`, `average` and `average_full`, named on the command line. There is no training job, artifact store, model registry or `promote`.
- Evidence: for all five models with stand-in weights, an integration test finds the stored values of a past day exactly equal to those of a backtest window.
- Revisit when: a fitted model is a production candidate.

### DEC-038: A model that fails gives the EPF naive forecast, a programming error does not

- Status: Accepted
- Date: 2026-12-28
- Area: ml
- Context: a day must not be left without a forecast because weights cannot be loaded or a device runs out of memory, and a bug must not be hidden.
- Decision: an `EppError` from the model (unloadable weights and a full device included, `StoreError` excluded) stores the EPF naive forecast with `fallback` true and the config `{"kind": "baseline"}`, and logs an error. A weights loader also turns the base error of the HTTP client of the hub (`httpx2.HTTPError`) into an `EppError`, because an interrupted download raises `RemoteProtocolError`, which is neither an `OSError` nor a `RuntimeError`. At prediction only the out-of-memory errors of torch and TabPFN become an `EppError`; everything else propagates. Without an EPF naive forecast nothing is stored. A missing input follows DEC-024 and DEC-032.
- Evidence: tests for unloadable weights, out of memory, a `TypeError` and missing reference prices. `tabpfn` 10.4.0 turns `torch.OutOfMemoryError` into `TabPFNOutOfMemoryError` (`tabpfn/errors.py`, `handle_oom_errors`), and the HTTP and cache errors of `huggingface_hub` derive from `OSError` (https://huggingface.co/docs/huggingface_hub/package_reference/utilities and the installed classes), while the errors of `httpx2` 2.18.1 derive from `httpx2.HTTPError`; tests with a fake hub that raises each.
- Revisit when: the scheduler exists and fallbacks need an alert, or a retry on the CPU is worth it.

### DEC-039: The live fallback band is widened to hold its forecast

- Status: Accepted
- Date: 2026-12-28
- Area: ml
- Context: the fallback band is the naive forecast plus quantiles of its past errors (DEC-024). Errors of one sign put the forecast outside its band, and the table requires `p10 <= p50 <= p90`.
- Decision: for a fallback only, P10 is `min(p10, p50)` and P90 is `max(p90, p50)`. An unsorted band of a model's own still fails the insert. On such a day the live band, pinball loss and coverage can differ from the backtest.
- Evidence: integration tests with rising prices and with an unsorted band of a model.
- Revisit when: the band method of DEC-024 changes.

### DEC-040: A forecast is live if it was made before the gate closure; only live runs are scored and they are kept

- Status: Accepted
- Date: 2026-12-28
- Area: ml
- Context: a past day can be forecast, so forecast then score would give scores on the holdout (DEC-021), and a rerun must not rewrite the live record. The first published version of a price file is not knowable from the database: HEnEx republishes files, and with a missed first version a late run looked live.
- Decision: a run is live if and only if its `created_at` is before the gate closure of its delivery day, 13:00 Athens on D-1 (`admie.gate_closure`), before which no price of the day can exist. `epp score` scores live runs only, and `replace_forecast` never replaces a live run with one that is not. Reruns of one model and day are serialised by `pg_advisory_xact_lock`, taken first, and `created_at` is `clock_timestamp()` read after the lock, the same value the replace rule uses (`now()` is the start of the transaction, before the wait). A run between 13:00 and the publication around 14:20 is not live; the daily job runs at 10:00. A live forecast of a model is also never replaced by a fallback, before the gate closure too: a rerun during an outage must not turn a model's forecast into the EPF naive one (added 2026-12-28).
- Evidence: `docs/data-availability.md` (no price before the gate closure); tests at the boundary, with only a republished price file stored, and of two reruns across the gate closure. Advisory locks end with the transaction (https://www.postgresql.org/docs/19/explicit-locking.html#ADVISORY-LOCKS), and `clock_timestamp()` changes within a statement where `now()` does not (https://www.postgresql.org/docs/19/functions-datetime.html#FUNCTIONS-DATETIME-CURRENT).
- Revisit when: the gate closure of the day-ahead market moves, or the history of replaced runs is stored.

### DEC-041: A forecast is derived output: one row per model and day, replaced on a rerun

- Status: Accepted
- Date: 2026-12-28
- Area: data
- Context: `observation` is append-only, but a forecast can be computed again from it.
- Decision: `forecast_run` is unique on model and delivery day. A rerun deletes and inserts in one transaction (live runs excepted, DEC-040), deletes cascade, and scores are upserted on `run_id`. A run records the issue time, data cut-off, git commit and dirty flag, lock hash and model config (for an average, the names of its members).
- Evidence: `ON CONFLICT DO UPDATE` is atomic (https://www.postgresql.org/docs/19/sql-insert.html), and `transaction()` on an autocommit connection is a real transaction, rolled back on an exception (https://www.psycopg.org/psycopg3/docs/basic/transactions.html); postgres 19.0, psycopg 3.3.10.
- Revisit when: the public site needs the history of replaced forecasts.

### DEC-042: Live scores use the metrics of the backtest and the EPF naive as known at issue time

- Status: Accepted
- Date: 2026-12-28
- Area: ml
- Context: a live score must be comparable with the backtest.
- Decision: `forecast_score` holds MAE, the EPF naive MAE, rMAE (NULL when the naive MAE is 0), the mean pinball loss of P10 and P90, and the coverage in percent, computed with `backtest/metrics.py` on every quarter-hour of the day. Every quarter-hour price must be published.
- Evidence: tests against a calculation by hand and with an exact naive forecast.
- Revisit when: rolling or monthly live scores are needed.

### DEC-043: The leaderboard merges recorded runs on their common days and one data cut-off

- Status: Accepted
- Date: 2026-12-28
- Area: ml
- Context: Phase 4 needs one ranking of all models, but they were scored in separate runs.
- Decision: `epp report` merges the `forecasts.csv` of recorded runs on the days all of them scored and says how many days the runs have, how many are excluded and why. It refuses different data cut-offs, holdout days, a day without all its quarter-hours, and a model in two runs whose forecasts differ by more than 0.01 EUR/MWh or are there in only one of them; otherwise the first run's copy is kept. Actual prices are read from the database at the cut-off of the runs. No model is run again.
- Evidence: `docs/backtests/phase-4-leaderboard.md` and `phase-4-leaderboard-2026.md`: the models in more than one run are identical, and the scores equal those of the recorded reports. A run with the 40 worst days of a model blanked would lower its MAE from 15.82 to 12.57, which the list of excluded days shows.
- Revisit when: runs must be compared across cut-offs, or a GPU or library change moves a model that is in two runs by more than the tolerance.

### DEC-044: The model to promote is selected with a Model Confidence Set, not with more pairwise tests

- Status: Accepted
- Date: 2026-12-28
- Area: ml
- Context: the leaderboard runs about 40 Diebold-Mariano tests per scope without adjustment, so some p-values near 0.05 are chance.
- Decision: the pairwise tests stay in the leaderboard as description, marked as not adjusted. The final selection from the whole set (`epp promote`, or the holdout) uses the Model Confidence Set of Hansen, Lunde and Nason (Econometrica 79(2), 2011) on the daily MAE. A single test of a challenger against the incumbent needs no adjustment. Not built.
- Evidence: a Holm correction, calculated by hand over the 14 tests against `lear`, removes the wins of `xgboost_henex` (p 0.012) and `lightgbm_henex` (p 0.038) on the days from 2025-11-01, and keeps them on all 912 days. Lago et al. 2021 (Applied Energy 293) recommend testing differences with Diebold-Mariano type tests, and some electricity price studies add the Model Confidence Set. A search found no agreed correction for this field.
- Revisit when: only a few candidates are left to choose from, or the holdout comparison is designed.

### DEC-045: The web server: nginx with the built site in the image, the export on a read-only volume

- Status: Accepted
- Date: 2026-12-28
- Area: deploy
- Context: DEC-019 puts a static file server behind a Cloudflare Tunnel. The site is a few built files and four JSON files that are replaced daily. DEC-035 asked for the smoke test to run against the production server once it exists.
- Decision: the image of `deploy/web/` builds the site with Node and serves it with the official nginx mainline alpine-slim image, run as uid 101 with our own `nginx.conf`. Both base images are pinned by tag and digest and Dependabot covers them. The build runs `apk upgrade`, so a rebuilt image has the Alpine security fixes even while the pinned image lags; two builds of one commit can therefore differ. Text files are precompressed with gzip; the data is compressed on the fly. The export is the named volume `export-data`, mounted read-only and owned by uid 10001, the user of its writer. Security headers and cache rules are in `nginx.conf` only: hashed assets are immutable, everything else is `no-cache` with an ETag. HSTS is left to the TLS end. The compose service `web` publishes on 127.0.0.1, is read-only, has no capabilities, has memory and process limits and is on the `edge` network, which Postgres is not on. The smoke test (`make site-smoke`) runs this image as the compose file does, and tests the headers, methods, unknown paths, caching and a replaced file; the test server of the site is removed, which settles the revisit note of DEC-035 about the header. CI builds and tests the image and pushes it nowhere.
- Evidence: compared on 2026-12-28 with Trivy 0.77.0 and by running them. static-web-server 2.44.4 is the smallest (12 MB, and Trivy finds no package to check in it) but sends no ETag and answers `OPTIONS`, and its image without packages has no tool for a health check. Caddy 2.11.9 does all of it in few lines, but is 92 MB, its pinned image had 22 high findings (Go and Alpine), and its binary carries a file capability that fails under `cap_drop: ALL` with `no-new-privileges`. `nginxinc/nginx-unprivileged` had last been rebuilt on 2026-10-19, at nginx 1.31.7. `nginx:1.31.11-alpine-slim` (rebuilt 2026-12-12, 29 MB) had 9 high findings, all in Alpine packages with fixes, which the upgrade installs.
- Revisit when: the official image is no longer rebuilt, the site needs brotli or anything dynamic, or the tunnel is set up (the loopback port and HSTS).

### DEC-046: Local database backups: pg_dump from the database's own image, proved by restoring

- Status: Accepted
- Date: 2026-12-28
- Area: deploy
- Context: DEC-019 kept no backups because every source can be downloaded again, and accepted that the record of live forecasts and daily scores would be lost. A local dump is cheap and protects against a bad migration or a mistake, though not against a dead disk.
- Decision: `deploy/backup/backup.sh` streams `pg_dump` (custom format, zstd) out of the running `db` container, so the client is always the pinned image and no password is used (connections inside the container are trusted by the image). One session exports a snapshot that the dump and the recorded facts share: the schema version, the rows of every table and a SHA-256 of the observations in key order. Files are written under temporary names, mode 0600, and renamed, the manifest last; the newest 14 are kept, and only files with the exact names are deleted. `restore-check.sh` verifies the checksum, restores into a new container from the pinned image and compares the facts. It cannot reach the dev database: it never calls Compose, mounts nothing, runs with `--network none` and removes only its own container and anonymous volume. The integration tests run both on a disposable database, and `make lint` runs shellcheck. No schedule, off-site copy or encryption yet.
- Evidence: the need is a nightly logical copy of one database of about 1.2 GB. `pgBackRest` and Barman manage physical backups and WAL archives, more than that needs, and `postgres-backup-local` is a container that runs all the time and does not record what a restore should give back. Run on the dev database on 2026-12-28 (1195 MB, 5,705,127 observations): a 33 MB dump in 44 s, and a restore check in 72 s that matched every row count and the hash.
- Revisit when: the jobs image schedules it, an off-site destination is chosen, or losing a day of live forecasts is too much (WAL archiving).

### DEC-047: The average and its band stay as they are

- Status: Accepted
- Date: 2026-12-28
- Area: ml
- Context: the band of the averages covers more than 80% of the prices, and more members or fitted weights might lower the error.
- Decision: the band is not recalibrated, no member is added to the average and no weights are fitted.
- Evidence: `docs/backtests/phase-4-band-and-average.md`. 11 band and 10 point candidates, fixed before scoring, chosen on 2024-07-01 to 2025-12-31: none gains 1% with a Holm-adjusted Diebold-Mariano p below 0.05. The best gain 0.19% of pinball loss (band) and 0.28% of MAE (point).
- Revisit when: the coverage of the live forecasts stays far from 80% in some hours (then quantile tracking is the first candidate, which covered 79% to 80% in every hour at about the same pinball loss), or a new model comes close to the two members.

### DEC-048: xgboost 3.5.0, which changes the forecasts of the XGBoost variants

- Status: Accepted
- Date: 2026-12-28
- Area: ml
- Context: an upgrade of the Python libraries brings `xgboost-cpu` from 3.4.1 to 3.5.0, with `psycopg`, `hypothesis` and `testcontainers`. Only `xgboost-cpu` can change a forecast.
- Decision: take 3.5.0. The recorded runs of the XGBoost variants stay as they were recorded and are no longer reproduced by a rerun.
- Evidence: the variants were recomputed on the CPU with the data cut-off of the recorded runs; the baselines on the same days are identical. On the 912 days from 2024-01-01 to 2026-06-30 the MAE of `xgboost` goes from 18.31 to 18.41 EUR/MWh (0.5% worse, Diebold-Mariano p 0.012) and that of `xgboost_henex` stays at 17.85 (p 0.96). On the 181 days of 2026 `xgboost_full` goes from 18.26 to 18.27 (p 0.81). Single quarter-hours move by 2 EUR/MWh on average and at most 67. On 42 days the change was up to 0.48 EUR/MWh in either direction, so a short window does not show it. Version 3.5.0 gives the same forecasts in two runs. No XGBoost variant is in the average that leads the leaderboard.
- Revisit when: an XGBoost variant is considered for production (then record a new run with this version), or a later release moves the forecasts again.

### DEC-049: Errors per price regime are reported with thresholds known in advance, and select nothing

- Status: Accepted
- Date: 2026-12-28
- Area: ml
- Context: one MAE over all intervals hides how a model does on negative prices and on spikes.
- Decision: the leaderboard scores each model on three regimes of the actual price: at or below 0, spikes, and the rest. A spike is above the 95% quantile of the prices of the 365 days before its delivery day, so the threshold is known at issue time and does not move with the scored window. A day without 365 days of prices before it is in no regime. Count, MAE, bias, pinball loss and coverage are shown. The tables do not select a model and have no test.
- Evidence: the regime is known only from the outcome, and conditioning a score on the outcome favours forecasts that expect the extreme more often than it happens (the forecaster's dilemma, Lerch, Thorarinsdottir, Ravazzolo and Gneiting, Statistical Science 32(1), 2017). The results are in `docs/backtests/phase-4-leaderboard.md`.
- Revisit when: spikes or negative prices matter enough to select on, which then needs a weighted proper score (for example the threshold weighted CRPS of the same literature).

### DEC-050: The daily run is `epp daily` with one process per step, and a catch-up every 30 minutes

- Status: Accepted
- Date: 2026-12-28
- Area: deploy
- Context: the forecast is issued at 10:00 Athens on D-1 and is live only if stored before 13:00 (DEC-040). The prices come in the afternoon. The machine may be off or asleep, and supercronic does not run a missed line.
- Decision: the schedule is `deploy/crontab` (Athens time): ingest 09:45; ingest, forecast with `average_full` and export 10:00; score and export 14:30, 16:30 and 20:00; and every 30 minutes from 10:15 a catch-up that forecasts tomorrow if none is stored, or, before the gate closure, if the stored one is a fallback. A forecast step that fails and leaves nothing stored is followed by `epp forecast --naive`, the fallback code of the job without the model. The time limits from 10:00 (ingest 20 minutes, forecast 120, naive 10) end before 13:00. A step leads its own process group and the whole group is killed at the limit. The chain is in Python (`jobs/daily.py`), not in a shell script, because it computes dates in Athens time, asks the database which days are due, and is tested with the rest. Ingest, forecast, score and export each run as an `epp` process with a time limit, so a failure, a hang or running out of memory in one does not stop the next; the job exits non-zero if any failed. A file lock lets one job run at a time. Ingest covers tomorrow and the 7 days before it, and scoring the same days. The catch-up never changes what a forecast may read (only data available at 10:00) and never replaces a live one: after 13:00 it only fills a missing day, which is stored as not live, labelled so on the site and never scored.
- Evidence: in the dev database the ADMIE requirements and availability files, which `average_full` uses and the backtest read, have `available_at` 09:40 Athens on every day from 2026-12-18 to 2026-12-27 (median 09:35 over the history, `docs/data-availability.md`). An ingest at 09:35 would miss them and the forecast would fall back or see a weaker input. The price files have been stamped 15:15 to 15:27, hence more than one score time.
- Revisit when: the training job exists, or a run is missed in a way the catch-up does not cover (it has no alert).

### DEC-051: The jobs image: the layout of the repository, supercronic, and the commit recorded at build time

- Status: Accepted
- Date: 2026-12-28
- Area: deploy
- Context: every stored forecast records the git commit and the hash of `uv.lock`, and every export is checked against `schemas/`. The image has no repository. A non-editable install has neither file next to the code, and the export failed there.
- Decision: a multi-stage build from digest-pinned images: `uv sync --locked` without the dev group, with compiled bytecode; the final stage has no uv and no compiler and runs as uid 10001 on a read-only root. The image keeps the layout of the repository (`/app/ml-python` with `pyproject.toml`, `uv.lock` and `src`, and `/app/schemas`) and installs the package editable, so the code finds the lock file and the schemas as it does in a checkout, without a setting for each. These files belong to root, so the jobs can only read them. The build argument `TORCH` picks the group `deep-cpu` or `deep-gpu`. The commit and the dirty flag are build arguments (the make targets read them from git; the build fails without them) and reach the code as `EPP_GIT_SHA` and `EPP_GIT_DIRTY`; one without the other is an error, and without both git is asked, which the image does not have, so nothing is recorded that is not known. Weights, archives, request counts and logs are on a volume. supercronic 0.2.52 is downloaded with a SHA-256 that we recorded, because the project publishes only SHA-1 (ours matched theirs). The image is pushed nowhere. CI checks the Dockerfile and the crontab (`make lint-image`) but does not build the image, which takes about 4 minutes on a desktop with torch.
- Evidence: image sizes CPU 2.6 GB, GPU 10.3 GB.
- Revisit when: the image is published, or CI time allows building it.

### DEC-052: The jobs connect as a role that owns nothing

- Status: Accepted
- Date: 2026-12-28
- Area: deploy
- Context: docs/PLAN.md asks for the jobs to connect as a role that can read and insert but owns nothing, with migrations run by the owner and passwords as Docker secrets.
- Decision: a migration creates `epp_jobs` without login or password: `SELECT` on the tables, `INSERT` on `observation`, `INSERT`, `UPDATE` and `DELETE` on the three forecast tables, no temporary tables. `make jobs-role` sets its login and a random password, which is in `deploy/secrets/` (the directory is 0700; the file is readable so the container's user can read it) and reaches the container as a Compose file secret, named by `EPP_DATABASE_PASSWORD_FILE`, never in a variable or on a command line. A new table needs its grant in its own migration. The password is set by `deploy/set-jobs-password.sh` with psql's `\password`, which sends only a SCRAM hash, so a failed statement cannot write it to the server log. A dump has grants but no roles, so `restore-check` restores with `--no-privileges`, and a real restore creates the role first. The dev commands and `make` recipes outside the container still use the owner.
- Evidence: the integration tests run the writes of the jobs as `epp_jobs` and check that updating or deleting observations, truncating, creating, altering and dropping are refused.
- Revisit when: a job needs to write another table, or the web or a tunnel needs its own role.

### DEC-053: The daily job can run the pretrained models on another machine

- Status: Accepted
- Date: 2026-12-28
- Area: engineering
- Context: the jobs run on a small laptop. One `average_full` forecast takes 19 minutes on 4 CPU threads of a desktop and 49 seconds on its GPU, and the laptop has no NVIDIA GPU.
- Decision: one setting, `EPP_FORECAST_ON=local|desktop|colab` (default `local`), says where Chronos-2 and TabPFN-2 run in the daily job. Only `epp daily` reads it, and passes it as `epp forecast --on`. The database, the ingest, the features, the average, the storing and the export stay on the laptop: one standalone file (`models/worker.py`) gets the arrays of one model call and returns its quantiles. `colab` runs `colab run --gpu T4` with a generated script that installs the locked versions of `chronos-forecasting` and `tabpfn`. `desktop` sends the request to a forced SSH command that runs the worker in our GPU image, so the key can do nothing else and no code is sent. A remote failure stores nothing and the forecast is made on the laptop, then the naive one as before. The stored run config has `forecast_on` and the GPU name.
- Alternatives: exchanging files through Google Drive (a second sign-in and two ends to watch), a CI runner on a GPU machine (a service to run, and it runs code from the repository), SSH to a notebook (Colab does not offer it on the free tier).
- Consequences: with `colab` the inputs of the forecast, HEnEx prices among them, go to Google, and whether their terms allow that is not confirmed, so it is off by default. A free GPU is not guaranteed, hence the local fallback. The Colab CLI (0.8.1) has no keyring in a container, so its login is a plain file on a volume of its own (`colab-login`), and its 1.0 release changes the login, so it is pinned. A forecast makes two calls, one per model.
- Evidence: the worker, run through the desktop path on an RTX 4070 Ti on 2026-12-28 with a real day's inputs, gave exactly the quantiles of the local models (difference 0). A prototype ran both models on a Colab T4 in 74 s the same day; the built `colab` path has not been run against Colab.
- Revisit when: the Colab CLI 1.0 is out, free GPUs are refused often (the warnings of the daily job show it), or the HEnEx terms are settled.

### DEC-054: Coolify runs the daily run on the home server, from a Compose file of its own

- Status: Accepted
- Date: 2026-12-28
- Area: deploy
- Context: the home server already runs Coolify, which clones the public repository and deploys a Compose file. `make up` does things that it does not: it passes the commit to the build, runs the migrations, sets the login and password of `epp_jobs` from a file, and mounts files of the checkout.
- Decision: `deploy/coolify/docker-compose.yaml` (base directory `/deploy/coolify`, where Coolify finds it without a setting in its web UI), with the services, images, limits and networks of `deploy/docker-compose.yml`; a unit test fails when they differ. The migrations and `deploy/set-jobs-password.sh` are built into two one-shot images (`deploy/coolify/Dockerfile`). Coolify deploys the file as a raw Compose file: its default puts every variable into every container and connects every service to one network, so the web server would reach Postgres and hold the passwords. The passwords are runtime-only Coolify variables. The login step writes the jobs' password to a volume that only it and the jobs mount, because Compose refuses a secret from a variable in a read-only container. The SSH key and host key of the desktop (DEC-053) are put on that volume once by hand, the key generated there, so they are in no variable; the Colab login has its own volume, as in the other file. The commit is the build argument `SOURCE_COMMIT`, which the Compose file does not name: Coolify would create an empty variable of that name, which hides its value. The web server listens on 127.0.0.1:8092, with no domain; Tailscale reaches it. We keep our own `db` service and supercronic instead of Coolify's managed Postgres and scheduled tasks: the same setup runs on any machine with Docker, the schedule is in Athens time and in git, one lock runs one job at a time, and the catch-up makes a forecast that a restart or a redeployment cut.
- Alternatives: plain Compose over SSH (needs a checkout and `make` on the server, and a second place that manages it); Coolify's managed Postgres and scheduled tasks (the database, its version and the schedule would be settings of one server, not files of the repository).
- Evidence: the Compose file was run locally without `make`, from a fresh clone, with a variable file as Coolify writes it: healthy database, migrations, login of `epp_jobs`, web page, a second `up` without changes. The behaviour of Coolify was read from its 4.7.13 source. It has not run on Coolify yet.
- Revisit when: Coolify changes how it handles raw Compose files, the images are built by CI (Phase 7), or the public tunnel is set up.

### DEC-055: The website export: four checked JSON files, one model, replaced file by file

- Status: Accepted
- Date: 2026-12-28
- Area: engineering
- Context: the site is static and reads only JSON (DEC-014), and a half-written or wrong file must not reach it.
- Decision: `epp export` reads everything in one REPEATABLE READ, READ ONLY transaction and checks each document against `schemas/` with jsonschema (format checks on), and also the quarter-hours of each Brussels day, the order of the band and the order of the days. Only then it writes temporary files in the output directory (mode 0644) and renames them. Each rename is atomic, the set is not: a reader between two renames, or after one that failed, sees an old and a new file. It exports one model (`average_full`, provisional), the last 14 delivery days with a forecast and all its live scores. An empty database gives valid empty files.
- Evidence: integration tests for both clock changes, a fallback day, an empty database, a failing check that leaves the old files and a concurrent write. Without the format extra jsonschema does not check `date-time` (https://python-jsonschema.readthedocs.io/en/stable/validate/#validating-formats). A separate review read the files 1,821 times while two exports ran at once, and all were valid.
- Revisit when: Phase 4 picks the model, or a reader must see all files change at once (then swap a directory).

### DEC-056: Real prices are exported only on request and only for live days

- Status: Accepted
- Date: 2026-12-28
- Area: data
- Context: the HEnEx terms prohibit republishing their prices. The P50 of a fallback forecast is the EPF naive forecast, a copy of the price of D-1 or D-7. Real prices next to a forecast made afterwards would be an unofficial look at the holdout (DEC-021), which `epp score` refuses.
- Decision: without `--with-actuals` no actual price is written and fallback days are left out of `forecasts.json` (they stay in the status and the scores). With it, actual prices and fallback days are written for live days only, and the command logs a warning. The setting `EPP_EXPORT_WITH_ACTUALS` (default false, set in `deploy/.env` for the jobs) is the same as the flag for every export.
- Evidence: tests that no exported number equals a stored price without the flag, and that a day made after its gate closure has no actual price and, if it is a fallback, is not exported. The daily scores do not give a price back: only the mean price of a day follows from them, and only when every price is on one side of the forecast (1 of 181 days in the backtest of 2026), which a reader cannot see.
- Revisit when: the maintainer settles what the public site may show under the HEnEx terms.

### DEC-057: The leaderboard file comes from named backtest runs

- Status: Accepted
- Date: 2026-12-28
- Area: ml
- Context: the forecasts of a backtest are in its run folder, not in Postgres, and change only when a backtest does.
- Decision: `epp export --leaderboard-run DIR` (repeatable) merges the runs with the code of `epp report` and scores the common days from 2025-11-01, which the pretrained weights cannot have seen. Without the option `leaderboard.json` is left as it is. In Docker it is put on the export volume by hand (`make jobs-leaderboard`), never by the schedule.
- Evidence: an integration test with two run folders. For the five long runs all 15 rows equal the recorded leaderboard.
- Revisit when: backtest forecasts are stored in the database, or the scheduler has to refresh the leaderboard.

### DEC-058: The site's charts read their own files of the export

- Status: Accepted
- Date: 2026-12-28
- Area: data
- Context: the site is rebuilt around charts, which need the market series, years of daily prices and volumes, and the forecasts and errors of every backtest model.
- Decision: `epp export` also writes `market-recent.json` (every series, last 60 delivery days with data of a series that is not weather, every 15 minutes), `market-daily.json` (one row per delivery day from 2020-11-01) and, from the backtest runs, one `model-<name>.json` per model and `model-errors.json`. The arrays are columnar, so a file stays small and the site loads one or two models at a time. Forecast and weather series are as known at the issue time of their day. The live-days rule of DEC-056 is about prices next to the forecasts of `forecasts.json`: with the flag the market files hold the raw prices of every day, and the model files those of their backtest days, which end before the holdout. DEC-056 extends to HEnEx volumes and border flows: without `--with-actuals` no `market-daily.json`, price, volume, border or HEnEx load series, actual price, or model that is a copy of prices is written, and files of an earlier export that hold them are removed. Without the flag a model file also has null `p10`, `p50` and `p90` on the model's fallback days, where its forecast is the EPF naive one. A run records only their number, so they are the days on which the model's forecast equals the `epf_naive` column of the same run in every quarter-hour, and a run without that column is refused. An average leaves out the members that fell back, so its forecast is a copy only when all of them did, which the same rule finds.
- Evidence: integration tests of each point without the flag (the fallback days included), of the removal of the files and of both clock changes. With the flag on the dev database and three runs of 2026 every file was below 1.5 MB.
- Revisit when: a file grows past 1.5 MB, or the maintainer settles what the public site may show under the HEnEx terms.

### DEC-059: The website's charts are Apache ECharts, in six views

- Status: Accepted
- Date: 2026-12-28
- Area: frontend
- Context: the site is rebuilt around exploring the data and the models, which needs zoom, linked charts, heatmaps, candles and scatter plots. DEC-035 chose our own SVG code on D3 modules for one chart, and named zoom and several series as the reason to reopen it.
- Decision: Apache ECharts draws the charts, imported module by module, with the canvas renderer, so the Content-Security-Policy stays as it is. Views with a time axis have two date fields of the browser, linked with the zoom. One panel around each chart gives the title, legend buttons, keyboard reading and a table of the same values. The site has six views (forecast, prices, power mix, inputs, drivers, models), each loaded when first opened. The forecast view draws the real price and the forecasts in one chart: the latest days from `market-recent.json` and `forecasts.json`, or January to June 2026 from the model files. A forecast made after the prices of its day were known is never drawn next to the real price (DEC-021): such a day shows the price only. Without the market files the view draws forecasts only. A caption of a data chart says how to read it or computes its statement from the data shown.
- Evidence: the ECharts chunk is 217 KB gzipped. The Playwright suite loads every view from the web image and fails on a console error or a policy violation, scans each with axe in light and dark, and checks that a forecast made afterwards is not drawn next to the real price. The trial of DEC-035 found violations with the SVG renderer only.
- Revisit when: the download size matters, or a chart needs what ECharts cannot draw.

### DEC-060: The availability is also stored per unit

- Status: Accepted
- Date: 2026-12-28
- Area: data
- Context: the 2021 site had a heatmap with one row per power plant. DEC-022 stored the availability only per fuel, so that chart cannot be made. This replaces that part of DEC-022.
- Decision: one series per unit of `FUEL_BY_UNIT`, `admie.available_unit.<unit in lower case>` (MW, one value per delivery day), from the same file and with the same availability and gate closure rules as the per-fuel series. The per-fuel series stay and are what the models read. A unit that a file does not list has no row. A file counts as stored when any unit series has it, so a rerun of the ingest over a range downloads each availability file stored without units once more, and inserts no row that exists.
- Evidence: the parser adds each row to its unit and its fuel, so they agree; tests check it on the recorded files and in Postgres. The feature columns and values are the same with and without the unit rows. Old days are filled only when the ingest is run over them.
- Revisit when: a model is tried with per-unit inputs, or a plant is renamed and its two series should read as one.

### DEC-061: Long history in monthly market files and yearly model files

- Status: Accepted
- Date: 2026-12-28
- Area: data
- Context: the site lets the reader pick any dates. `market-recent.json` has 60 days, and the model files had only the days that every 2026 run scored. A full year of one model with a time stamp per value is about 1.7 MB.
- Decision: `market-YYYY-MM.json` has the layout of `market-recent.json` for one month, 15 minutes everywhere, and `market-months.json` lists them. A month is written again only when it can still change (a day of the last 7 days), when its file is missing, ends early or has other series (which covers a switch of `--with-actuals`, DEC-056), or with `--all-months`. A model file is `model-<name>-<year>.json`, from one run, which it names with its cut-off, with `start` and a step of 15 minutes instead of time stamps; `models-index.json` lists the days of each model. A year that a leaderboard run has of a model comes from that run, the other years from a history run (`--history-run`): a long run retrains in other weeks than a 2026 run, so its 2026 forecasts of a trained model differ and would not match the scores. Runs that do not settle this are refused. `ridge_long` and `lear_short` are left out: their runs record no data cut-off. The leaderboard rows also have RMSE and R2 (1 - SSE/SST on the scored intervals). `plants.json` is one document of its own with one value per unit and delivery day, as known at the issue time, written in full on every export: it is ADMIE data, so `--with-actuals` does not change it. The export step of the daily run has 30 minutes instead of 10, because the first export builds every month and took 6 to 7 minutes; it runs after the forecast is stored, so it cannot make a forecast late.
- Evidence: integration tests of both kinds of file and of each leak rule. On the recorded runs of 2026-12-16 the forecasts of `ridge`, `lear`, `xgboost` and `lightgbm` differed between the long and the 2026 runs by 1.4 to 2.8 EUR/MWh on average, and those of `chronos`, `tabpfn` and the baselines were equal.
- Revisit when: backtest forecasts are stored in the database, or a month or year file grows past 1.5 MB.

### DEC-062: A forecast run stores every model it computes

- Status: Accepted
- Date: 2026-12-28
- Area: ml
- Context: `average_full` computes its two members and the baselines, but only the average was stored, so they could not be compared on live days, which are the true holdout.
- Decision: one `epp forecast` stores, in one transaction, a `forecast_run` for the asked model, each member of an average and `yesterday`, `last_week` and `epf_naive`. No model runs twice. Each run has its own `fallback` flag and config: a member that fell back is marked, a baseline is not a fallback. The live record is kept per model: a run that may not be replaced is kept with a warning and the others are still stored; only if the kept one is the asked model's does the command fail, after storing the others. A member or a baseline with a missing value is left out with a warning. If the asked model cannot run, its EPF naive fallback and the baselines are stored, but no member. The band of a baseline is widened where needed to hold its forecast, which the table requires. The daily job and the export still look only at `average_full`, so no public file changes (DEC-056).
- Alternatives: storing only the members and `epf_naive` (the other two baselines need no special case); storing every member as a fallback when the computation fails (a member that did not fail would be marked as if it had).
- Consequences: six runs a day instead of one. `epp score` scores all of them. The scores of the other models are only in the database.
- Evidence: integration tests that each stored model equals the backtest, that each model is loaded once, and for a member fallback, a kept run, a rerun before the gate closure, the scores and the export.
- Revisit when: the site shows other models, or the daily job runs a model that does not compute these.

### DEC-063: Any range of days, with at most 92 days every 15 minutes

- Status: Accepted
- Date: 2026-12-28
- Area: frontend
- Context: the export has every month of the market and every year of the models (DEC-061), and the reader should be able to pick any dates. This replaces the two periods of the forecast view and the use of `market-recent.json` in DEC-059.
- Decision: the site reads `market-YYYY-MM.json` and `model-<name>-<year>.json` for the days of a range, and no more. A chart draws at most 92 days every 15 minutes. For a longer range the forecast view draws the average of each day (`market-daily.json` and the means of the model files) and the mix view the daily values, both saying so; the inputs and drivers views, whose series have no daily file, use the last 92 days of the range and say so. Backtest forecasts and live forecasts are told apart in words; from 2026-07-01 only live forecasts are drawn (DEC-021). The availability per plant has its own view, because it is about what could run rather than what was sold, has its own file and is tall. An API view lists the data files with the fields read from their schemas.
- Evidence: measured with the real export of 2026-12-28, served by the web image to Chromium on the desktop machine, as the time from a change of the dates to the charts drawn. Whole months are loaded, so a range of 92 days holds four months.

  | 15-minute days | Forecast view | Inputs view (11 charts) | Forecast, CPU slowed 4 times | Inputs, CPU slowed 4 times |
  |---|---|---|---|---|
  | 92 | 0.6 s (723 KB sent) | 1.0 s (539 KB) | 2.4 s | 4.4 s |
  | 186 | 1.0 s (1.1 MB) | 2.1 s (927 KB) | 4.0 s | 13 s |
  | 366 | 1.7 s (1.4 MB) | 3.5 s (1.6 MB) | 6.8 s | 21 s |
  | 2000 | 8.8 s (5.2 MB) | 17 s (5.0 MB) | 38 s | 89 s |

  A slowed CPU stands for a phone, which was not measured itself. 92 days keeps a change of dates near a second on the desktop and under five seconds slowed.
- Revisit when: the files get a coarser resolution or a daily file of the inputs, or a phone measures slower than this.

### DEC-064: Every model's stored forecasts and live scores are on the site

- Status: Accepted
- Date: 2026-12-28
- Area: data
- Context: the daily run stores six models (DEC-062), but the export wrote only the last 14 days of `average_full` (DEC-055), so the others could not be seen, and older forecasts were lost to the reader.
- Decision: `epp export` writes every stored forecast of every model to `live-<name>-<year>.json`, in the columnar layout of the backtest's model files with one record per day (`issued_at`, `made_at`, `live`, `fallback`), listed by `live-index.json`; `scores.json` has every score of every model; `forecasts.json` is gone. Prices are rounded to cents. The rules of DEC-056 are unchanged: without `--with-actuals` there is no actual price, fallback day or simple rule in a live file; with it, actual prices stand only next to days made in advance. The scores are written either way: they are errors, not prices. The status and the stale line stay about `average_full`. The site compares the models on live days in the forecast view, apart from the backtest ranking: a ranking over the days on which every scored model has a score, which says how many those are.
- Alternatives: one file per day (a year of one chart would take 365 requests); keeping `forecasts.json` for the latest days beside the live files (two layouts for the same numbers).
- Evidence: integration tests of each rule with and without the flag, of days of two years and of both clock changes. A year of one model is 35,040 quarter-hours in at most five arrays, the size of a model file (below 1.5 MB).
- Revisit when: a live file grows past 1.5 MB, or a model is added to or leaves the daily run, which changes the days that the ranking has in common.

### DEC-065: dbmate and uv images from Docker Hub

- Status: Accepted
- Date: 2026-12-28
- Area: deploy
- Context: the images came from ghcr.io. On the home server Docker sends its saved ghcr.io login with every request, and ghcr.io refuses even public images when that login has expired, so the build on Coolify (DEC-054) failed. The login belongs to other projects.
- Decision: take `amacneil/dbmate` and `astral/uv` from Docker Hub, where the projects publish the same images: the pinned digests did not change. This replaces the registry named in the dbmate decision.
- Alternatives: renew the login (it expires again, and this project needs no private image); vendoring the binaries (one more thing to update by hand).
- Evidence: both digests resolve on Docker Hub without a login.
- Revisit when: a project stops publishing there, or the pull limit of Docker Hub is reached.

### DEC-066: The places of the daily forecast are tried in order

- Status: Accepted
- Date: 2026-12-28
- Area: engineering
- Context: `EPP_FORECAST_ON` named one place (DEC-053), with the home server as its fallback. That server is a small laptop: its CPU takes far longer than a GPU, and it should only schedule. A free Colab GPU is not guaranteed.
- Decision: `EPP_FORECAST_ON` takes several places separated by commas. `epp daily` tries each in order until one makes the forecast, and this machine stays the last. `colab,desktop` is the setting of the home server. Each place has the same time limit (15 minutes), so the limit of the local forecast goes from 120 to 105 minutes: ingest, two remote places, the local forecast and the naive one still end before the gate closure.
- Alternatives: trying both places at once (two GPUs for one forecast, and a race over which is stored); a second setting for the failover (two names for one order).
- Evidence: tests of each order of failures and of the sum of the time limits.
- Revisit when: a third remote place is added, or the local forecast needs more than its limit.

### DEC-067: The desktop worker is a container with its own SSH server

- Status: Accepted
- Date: 2026-12-28
- Area: engineering
- Context: for `EPP_FORECAST_ON=desktop` the README asked for an SSH server on the desktop and a forced `docker run` in a user's `authorized_keys` (DEC-053). The desktop runs Windows, where that means an administrator installs a system service, and the login belongs to a user of the machine.
- Decision: `deploy/desktop/` adds `openssh-server` to the GPU image of the jobs. The server runs as the user of the jobs (uid 10001), so nobody else can log in; the root file system is read-only and no capability is left. Every login runs `worker.py` whatever it asks for, with one public key, no password, no terminal and no forwarding. The port is published on the Tailscale address of the desktop only. The host key stays on the volume of the weights. The protocol and the code of the jobs do not change: the host is an `ssh://user@host:port` address.
- Alternatives: the SSH server of the host (above); an HTTP service (a server, authentication and encryption to write, which SSH has).
- Evidence: on an RTX 4070 Ti through SSH, one Chronos-2 call took 6 s and one TabPFN-2 call 5 s with made-up inputs, with the same first quantiles as without SSH. A wrong key, another command and port forwarding were refused. Idle it uses 4 MB of memory and no GPU.
- Revisit when: the container does not come back after a restart of the desktop, because Docker starts before Tailscale has its address.
