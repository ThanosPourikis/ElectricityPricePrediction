# Plan: ElectricityPricePrediction rewrite (ML-first, Go product layer)

This file is the source of truth for the plan; update it in the same PR as any change of direction.

## Context

The repo started as a 2021 thesis: forecasting the Greek day-ahead electricity price (SMP) with Linear, KNN, XGBoost and LSTM models, plus a Flask/Plotly dashboard. It no longer runs, and its results are not trustworthy:

- **It won't run.** It used `DataFrame.append`, which pandas 2 removed, imported `posix.listdir`, needed a gitignored `config.py`, and depended on Dark Sky, which shut down in 2023.
- **Leakage and bugs:**
  - A shuffled `train_test_split` was used on time series.
  - The LSTM trained on 24-step windows but predicted the whole series as one sequence, and its validation scaler was fitted on the validation data.
  - The weather averaging only used Athens and Thessaloniki, then divided by 6.
- **Security:** request args were put straight into SQL f-strings, and the app ran with `debug=True`.
- **The market changed:** the EU day-ahead market moved to 15-minute periods (MTU) for delivery from 1 Oct 2025. Every "24 rows per day" assumption is now wrong.

**Outcome:** a correct, tested, reproducible Greek day-ahead price forecaster. Python does all the work as scheduled batch jobs that write to Postgres, and a static site shows the results from a daily JSON export. The repo is set up so agents can build and check their own work.

## Review changes (2026-12-14)

A best-practice review against the EPF (electricity price forecasting) literature and standard engineering practice. Each item is folded into the sections below; this list is only the changelog.

**ML**
1. **Availability rules per series.** The issue time must come after each input is actually published. ADMIE records the publication time of every forecast version (for example 09:20 and 13:20 Athens on D-1, to be confirmed), so `available_at` is the real publication time, not a rule. Phase 2 confirms the issue time against these times.
2. **Vintages are kept (bitemporal storage).** Upserts that overwrite revised values destroy what was known at issue time. Raw data is append-only with `available_at`, and features read "the latest vintage available at issue time".
3. **Weather as forecast, never as observed.** Features for day D use weather forecasts as issued before the issue time (lead about 14-38 h). Reanalysis or observed weather for day D is leakage. Per-city values are stored; aggregation is a feature choice tested in the backtest. As-issued weather exists only from 2024-03-14 (DEC-012).
4. **Stronger benchmarks.** Add the standard EPF naive (same hour last week for Mon/Sat/Sun, yesterday otherwise) and LEAR (lasso autoregressive), the usual open benchmark. A model only "wins" if it beats LEAR.
5. **Metrics fit for negative prices.** Drop sMAPE (Greek prices go to zero and below). Use MAE, RMSE, rMAE (relative to naive), pinball loss, interval coverage, and the Diebold-Mariano test for significance.
6. **No tuning on the test window.** Hyperparameters are tuned only on a validation window before each test window. Promotion needs a significant DM result against the incumbent. Live daily scoring is the true holdout.
7. **Two pretrained models, TabPFN-2 and Chronos-2 (DEC-025)**, with covariate support checked when they are added. Test periods that fall inside their pretraining data are excluded from their comparison.
8. **Reproducible runs.** Every training and backtest run records git SHA, `uv.lock` hash, data window, dataset hash, config and seed.
9. **Data quality and missing inputs.** Ingest checks (rows per day 92/96/100, duplicates, price bounds, gaps). If an input is missing at issue time, the job falls back to the naive forecast and flags it.
10. **Daily live scoring** once day D prices are published, stored in a table and shown in the frontend. This is the cheap monitoring that replaces Evidently for now.
11. **Delivery-day time zone.** Storage and checks use Brussels (SDAC market time) days. Athens and Brussels change DST at the same UTC instant, so both have the same 92/96/100-row days; only the day boundary differs by one hour. Phase 2 confirms which day and time zone the HEnEx and ADMIE files use.

**Engineering**
1. **YAGNI in Phase 1:** only the dependencies and `make` targets that Phase 1 uses. Each later phase adds its own.
2. **`docs/PLAN.md` is public:** neutral voice. From Phase 1 the repo copy is the source of truth.
3. **One migration tool, plain SQL:** dbmate (DEC-010). Python never creates tables.
4. **CI split:** unit tests plus integration tests on a disposable Postgres (Testcontainers) on every PR (fixtures only). Live tests against the real sources run locally with `make test-live` (DEC-020).
5. **Property-based tests** (hypothesis) for the time grid and DST code, and a coverage report.
6. **torch in its own dependency groups**: `deep-cpu` (the default, CI and machines without a GPU) and `deep-gpu` (CUDA, for local training), which conflict, so core installs and CI stay light (DEC-029).
7. **Branch protection on `main`** once CI exists: PR required, CI green, linear history. The maintainer sets it in the GitHub UI.
8. **Security for later phases:** non-root containers with digest-pinned base images and an image scan, no inbound ports for the jobs or the database, security headers on the static site, TypeScript strict plus lockfile audit for the frontend.
9. **Robust ingestion:** timeouts, retries with backoff, and API rate limits respected.
10. **Idempotent jobs:** a forecast rerun for the same issue date and model replaces its rows; only one training job runs at a time.
11. **Logs in containers:** JSON to stdout, plus the rotating file on a mounted `logs` volume.
12. **Data attribution** for HEnEx, ADMIE and Open-Meteo in the frontend.
13. **Caddy instead of Nginx, no micro-cache.** Superseded by the architecture review below: with a static site there is no reverse proxy of our own.
14. **Ideas from a sibling project:** an append-only decision log (`docs/decisions.md`), zizmor and actionlint on the workflows, an em dash pre-commit hook, `make verify`, and a pre-production "no compatibility shims" rule (Phase 1); Testcontainers for integration tests, and "where to change what" and pitfalls sections in AGENTS.md (Phase 2 on); the release-to-GHCR deploy flow, and Renovate for image digests (Phase 7).
15. **Development in WSL, `make` instead of `just`.** Development moves into WSL (Ubuntu), with the checkout on the Linux filesystem. There `make` is native and matches the maintainer's other projects, so the `justfile` becomes a `Makefile` (DEC-009).

## Architecture review (2026-12-14)

The earlier architecture (a Go API, gRPC control calls to a Python service, Caddy, MLflow) came from the 2024 refactor plan. Reviewed from what the forecaster needs, it was replaced:

1. **Batch jobs, no services (DEC-013).** Every task is an `epp` CLI command started by a scheduler. No gRPC, no long-running Python service, no Go API.
2. **Static site from a daily JSON export (DEC-014).** No API server, no write endpoints, no reverse proxy of our own.
3. **Run tracking and the model registry in Postgres (DEC-015).** No MLflow server.
4. **Self-hosted, zero cost (DEC-017, DEC-019).** Postgres, the scheduler and the static site run with Docker Compose on the maintainer's home server (a laptop). Local database backups with a tested restore (`make backup`, `make restore-check`, DEC-046); no off-site copy yet, so a dead disk still means downloading the data again (DEC-019) and losing the record of live forecasts and scores. Their schedule comes with the jobs image. The site is exposed only through a Cloudflare Tunnel; no port is opened to the internet. Postgres stays the store (Turso was checked and not adopted, DEC-019).
5. **Greek sources back (DEC-016).** The price comes from HEnEx and the forecasts from ADMIE, as in the thesis, with every published version kept. ENTSO-E is dropped.

## Architecture (decided)

```
scheduler (supercronic) ─► epp ingest | forecast | score | train | export
                                 │                                   │
                                 ▼                                   ▼
                         Postgres: data, forecasts,          versioned JSON ─► static site ─► browser
                         scores, runs, model registry
                                 │
                         model artifacts (volume)
```

- Every job is an `epp` CLI command that runs, writes to Postgres and exits (DEC-013). Nothing listens on a port.
- Postgres is the only store and the only interface between jobs. Model artifacts are files on a volume, referenced from the model registry table (DEC-015).
- The site is static: `epp export` writes versioned JSON after each forecast and score, and the frontend reads only that JSON (DEC-014). The database is never reachable from outside the host.
- The maintainer's home server runs Postgres, the scheduler, a static file server and `cloudflared` with Docker Compose (DEC-019), deployed by Coolify (DEC-054). Only the static site is reachable from the internet, through the Cloudflare Tunnel. A failed or missed job raises an alert.
- **Not used:** gRPC, a Go API, a reverse proxy of our own, MLflow, Feast, Redis, Garage, Evidently. Each decision record names when to reconsider.

## Runtime budget (measured 2026-12-14)

The jobs share the maintainer's home server with other services, so they must stay small and never starve it.

- **Host:** x86_64 laptop, Intel i7-8550U (4 cores, 8 threads), 14 GiB RAM, Ubuntu 26.04, Docker. About 7 GiB of RAM is in use by other services (about 8 GiB available), and the 2 GiB swap is half used. The root ZFS pool is 81% full (43 GB free); a second pool has about 630 GB free.
- **Postgres:** about 70 MB idle (measured on the pinned image), capped at 512 MB. The history loaded up to 2026-12-15 takes 870 MB on disk, before the series of DEC-022.
- **Jobs:** one at a time (the scheduler never overlaps them), each capped at 3 GB of RAM and 4 CPU threads, at low CPU priority so the other services keep theirs. Ingest, forecast, score and export take a few hundred MB and exit.
- **Training:** the weekly retrain runs at night inside the same 3 GB and 4-thread cap. A model that cannot train in that budget within about an hour is not promoted, whatever its accuracy (Phase 4 records each model's training time and peak memory next to its scores).
- **Disk:** data, the source file cache and model artifacts go on the pool with free space, not the root pool.
- **Network:** the stack publishes no port on an outside interface. Until the Cloudflare Tunnel of Phase 7, the web server listens on the loopback interface only and is reached through Tailscale (DEC-054).

## Forecasting problem (confirmed in Phase 2)

- **Target:** the Greek day-ahead market clearing price, as published by HEnEx.
- **Issue time:** D-1 at 10:00 Europe/Athens, before the 13:00 Athens (12:00 CET) gate closure. **Horizon:** every quarter-hour of day D. Phase 2 confirmed it against the publication times of every input over the whole history (`docs/data-availability.md`). On the few days when no ADMIE forecast is published by then, the input is missing at issue time and the forecast falls back (Phase 5).
- **Grid:**
  - The canonical grid is 15 minutes, in UTC (`timestamptz`). Delivery days are Brussels days. DST days have 92 or 100 quarter-hours.
  - Prices before Oct 2025 are hourly. They are stored at their own resolution (`resolution_minutes=60`) and expanded to 15 minutes when read (`epp.timegrid.expand_to_quarter_hours`). The backtest compares this with training on post-MTU data only.
  - Metrics are reported separately for the period after the change, and per year (the 2021-2023 crisis is its own regime).
- **Features:** only data available at issue time. Every row carries `available_at`, and a test enforces `available_at <= issue_time`.
- **History starts** 2020-11-01 (Greek target model go-live, same start as the thesis).

## Repository layout

```
ml-python/        pyproject.toml  Dockerfile  src/epp/{config,ingest,store,features,models,backtest,jobs,export}/  tests/  scripts/
frontend/         static site (Vite + TypeScript) that reads the exported JSON
schemas/          JSON Schemas for the export, used by `epp export` and the frontend tests
deploy/           docker-compose.yml  crontab  .env.example
db/migrations/    plain SQL (dbmate)
AGENTS.md  CLAUDE.md (-> @AGENTS.md)  Makefile  .github/workflows/  docs/PLAN.md (this plan)
```

Directories appear in the phase that first needs them, not earlier. The old code was removed in Phase 1 and stays available at tag `1.0.0`; its HEnEx and ADMIE scripts are the base for Phase 2 ingestion.

## Development environment

- Develop inside WSL (Ubuntu 26.04) with the checkout on the Linux filesystem (`~/Projects/ElectricityPricePrediction`), not under `/mnt/c`: file watching and I/O are faster, and paths, line endings and shell match the Linux CI runners.
- Tools inside WSL: git, `make`, `uv` (it installs the pinned Python), `gh`, and Docker Desktop's WSL integration for Testcontainers from Phase 2.
- The task runner is `make` (DEC-009). Every recipe is a phony target that runs a command; `make` with no target lists them.

## Phase workflow (decided)

- **One phase at a time.** Each phase gets its own branch (`phase-N-<slug>`) cut from the up-to-date default branch, and one PR.
- **Gate:** the next phase starts only after the previous phase's PR is merged (squash merge, the only method the repo allows). Then sync the default branch, cut the new branch from it, and continue. No stacked PRs and no work ahead of a merge.
- **Default branch:** `main`.
- This plan is the single central place for decisions and rules. Any new instruction is folded in here, in the same PR as the change.

## Engineering standards (apply to every phase)

- **Reuse what worked in the old code.** The thesis data acquisition (HEnEx and ADMIE scripts at tag `1.0.0`) is the base for ingestion. Its ML code is not reused: it had leakage (DEC-003).
- **Libraries before own code.** Use established libraries (pandas, requests, BeautifulSoup, statsmodels, scikit-learn) instead of writing parsers, HTTP layers or date logic ourselves. Own code is for what no library does: the availability rules, the bitemporal store, the features and the evaluation.
- **Zero cost (DEC-017).** Only free data sources and free hosting.
- **YAGNI.** Each phase adds only the dependencies, targets, directories and config it uses.
- **Current versions everywhere:**
  - The newest stable CPython that the heavy ML wheels support (check torch, xgboost and lightgbm wheels before pinning; fall back one minor version if needed).
  - Pin `requires-python`, add `.python-version`, use current releases of every library.
  - Check versions at the start of each phase. Do not copy version numbers from memory.
- **uv only:**
  - `pyproject.toml` with PEP 621 metadata, a committed `uv.lock`, and `[dependency-groups]` (`dev`, and from Phase 4 the `deep-cpu` and `deep-gpu` groups for torch: the CPU build by default and in CI, the CUDA build locally on a GPU machine).
  - No `requirements*.txt`, no Poetry, no pip-tools. CI and images use `uv sync --locked`.
- **Modern Python:**
  - `src/` layout, full type hints, ty with all rules as errors, ruff (lint and format).
  - pydantic-settings for config, `pathlib`, `zoneinfo` (no `pytz`), dataclasses or pydantic models instead of loose dicts.
  - pytest with markers (`integration`, `live`), hypothesis for time and grid code, a coverage report in CI.
  - No `print`: use logging. No bare `except`, no swallowed exceptions.
- **Logging:**
  - One setup in `epp/logging.py` (stdlib `logging`), configured once at the entry points.
  - Human-readable console output, plus rotating JSON log files under `logs/` (size-based rotation, path and level from settings). In containers: JSON to stdout, and the file on a mounted volume.
  - `logs/` is gitignored. Secret settings are `SecretStr`, and a test checks they are redacted.
- **External calls:** explicit timeouts, retries with exponential backoff on transient errors, and every failure logged with the request context (never a secret).
  - Request budgets per host (`ingest/ratelimit.py`, about 80% of a documented limit, a cautious guess where none is documented) are enforced on the client with `pyrate-limiter` and persisted in SQLite under `EPP_DATA_DIR`, so they hold across runs. Short waits block; a budget used up for more than 2 minutes, or an HTTP 429 with a longer `Retry-After`, stops the run cleanly (files already written stay, a rerun continues).
  - A source file that is mislabelled or fails the checks is skipped and counted. It fails the run only if its day is within `GAP_ERROR_WINDOW`, like a missing day.
- **Testing:** unit tests use only fixtures. `integration` tests use a disposable Postgres. `live` tests call real APIs and run only locally (DEC-020).
- **Security:**
  - Secrets only from the environment or `.env` (gitignored). Commit only `.env.example`.
  - gitleaks in pre-commit and CI; `uv audit` (preview) in CI on the locked dependencies.
  - Dependabot keeps uv, GitHub Actions and the compose images updated, and later npm and the Dockerfile base image.
  - GitHub Actions pinned to commit SHAs, least-privilege `permissions:` per workflow.
  - Parameterised SQL only.
- **Data licensing:** Open-Meteo data is CC BY 4.0, attributed as "Weather data by Open-Meteo.com". A few real HEnEx and ADMIE files are committed as test fixtures (DEC-018). Show attribution in the README and the frontend.
- **Decision log:** consequential choices go in `docs/decisions.md` (append-only, with evidence). The plan says what and when; the log says why.

## Phases

Each phase follows the workflow above, and each has a "done" check that an agent can run.

### Phase 0: Curated `main` branch (done)

- `main` has a curated history with original dates and no data files or secrets.
- The thesis is preserved at tag `1.0.0`.
- Merges are squash-only and branches are deleted on merge.

### Phase 1: Agent-ready skeleton (done)

- Branch `phase-1-skeleton`, cut from `main`. Merged, followed by the switch to WSL and `make` (DEC-009).
- **Remove the old code** (`src/`, `static/`, root `*.db`, `requirements_*.txt`, `build_*`, `yaml.yaml`, `.flake8`, the old pre-commit config). It stays in history and at tag `1.0.0`. The README is rewritten for the new project and links the thesis at `1.0.0`.
- `docs/archive/`: the `READMETODO.md` text, and notes on the ENEX archive scraper and the ADMIE file API endpoints.
- `ml-python/` package `epp`, following the engineering standards:
  - Runtime dependency: pydantic-settings only. Dev group: pytest, pytest-cov, ruff, ty. Dependency audit uses `uv audit`. (hypothesis arrives in Phase 2 with the first time-grid code.)
  - Python 3.15 (checked 2026-12-14: torch 2.15 ships cp315 wheels for Windows and Linux; xgboost and lightgbm ship py3 wheels).
  - The logging module, and a minimal `epp` CLI that loads settings and logs.
- `docs/PLAN.md`: this plan.
- `Makefile` targets: `setup`, `lint`, `fmt`, `test`, `audit`, `lint-workflows`, `verify`. Later phases add theirs.
- `AGENTS.md`: commands, layout, the "no leakage" and availability rules, where fixtures live, "never commit data or secrets". `CLAUDE.md` points to it.
- `.gitignore` for `data/`, `logs/`, `mlruns/`, `.env`. Commit only `.env.example`.
- CI (SHA-pinned, least-privilege, uv cache): `uv sync --locked`, ruff, ty, pytest with coverage report, gitleaks, dependency audit, and actionlint plus zizmor on the workflows. The uv version is pinned in the workflow.
- Dependabot for `uv` and `github-actions`. pre-commit: ruff, gitleaks, a 500 KB file limit, and an em dash check.
- `make verify` runs everything CI runs. `docs/decisions.md` records the decisions made so far.
- **After merge (maintainer, GitHub UI, still open):** a ruleset on `main` requiring a PR, the CI checks (python, audit, workflows, gitleaks, and integration from Phase 2) and linear history.
- **Done when:** `make lint test` passes on a clean clone; `uv run epp --help` writes a rotating log under `logs/`; the redaction test passes; the audit is clean; CI is green.

### Phase 2: Data ingestion and storage (done)
- **Migrations:** dbmate (DEC-010), plain SQL in `db/migrations/`, run from its pinned container image by `make migrate` against a dev Postgres 19 in `deploy/docker-compose.yml`. Python never creates tables.
- `epp/ingest/henex.py`: the day-ahead market clearing price from the HEnEx day-ahead result files (yearly archives and the daily publications page), based on the thesis script `data/get_SMP_files.py`. `epp/ingest/admie.py`: the day-ahead load and RES forecasts from the ADMIE file API (`getOperationMarketFilewRange`), every published version with its `file_published` time, based on `data/ADMHE_files.py` and `data/isp_data.py` (DEC-016). Built on `requests`, BeautifulSoup and `pandas.read_excel`. No token. DEC-022 adds the ADMIE ISP requirements (`admie.mandatory_hydro`, `admie.commissioning`, `admie.reserve_up`, `admie.reserve_down`), the unit availability per fuel (`admie.available_lignite`, `admie.available_gas`, `admie.available_hydro`, one value per delivery day; DEC-060 adds it per unit, `admie.available_unit.*`, not a model input) and, from the HEnEx results file, the volumes (`henex.volume.*`) and border flows (`henex.net_import.*`). Requirements and availability use only the versions published before the 13:00 Athens gate closure. DEC-023 adds the load and RES forecasts of the requirements file as the separate series `admie.load_forecast_isp` and `admie.res_forecast_isp`, which cover the days with no forecast file.
- `epp/ingest/openmeteo.py`: weather **forecasts as issued** for the 6 thesis cities (Athens, Thessaloniki, Patra, Pireas, Hraklio, Larissa): temperature, wind, cloud cover, shortwave radiation. Source: the 00 and 12 UTC runs of ECMWF IFS from Open-Meteo's Single Runs API, which go back to 2024-03-14; there is no as-issued weather before that (DEC-012). Per-city values are stored; no aggregation at ingest.
- `epp/store/`: a `series` table (id, source, unit) and an append-only `observation` table keyed by `(series_id, ts_utc, available_at)`, with `resolution_minutes`, `issued_at` (the publication time of an ADMIE version, or the weather model run) and `retrieved_at`. Every ADMIE version and every weather run is its own vintage. A HEnEx price gets its publication time. Re-ingesting identical data is a no-op. An "as of" query returns the latest vintage with `available_at <= t`. `epp/ingest/availability.py` is the one place that sets `available_at`.
- **Availability study (required output):** for each series, the publication times the sources record (ADMIE versions over the whole history) and how HEnEx results are timed, written to `docs/data-availability.md`. It confirms or moves the issue time and confirms the delivery-day time zone. First checks: the ADMIE RES forecast categories, the time zone of `file_published`, the file layouts around the October 2025 MTU change, and HEnEx files back to 2020-11.
- **Data checks** at ingest: every delivery day covered exactly once (92/96/100 quarter-hours, or 23/24/25 hourly), duplicates, prices inside the SDAC limits (-600 and 4000 EUR/MWh). A failed check stops the run with a clear log; files and model runs already written stay. A day with no file is a warning until it is overdue (a day plus the publication lead after its file is due), then an error; with `--source all` the other sources still run.
- Fixtures under `tests/fixtures/`: real HEnEx and ADMIE files and Open-Meteo runs for short windows (the Oct 2025 MTU change, the Oct 2025 and Mar 2026 DST changes, and 2024-10-27, an old-layout autumn DST day), kept small.
- Integration tests start Postgres with Testcontainers, so `make test-integration` runs the same way locally and in CI. `make test-live` runs a real 3-day ingest locally. It does not run on GitHub: HEnEx answers its runners with HTTP 403 (DEC-020).
- `make migrate`, `make ingest`, `make test-integration` and `make test-live` targets. `make verify` includes the integration tests.
- **Rework on this branch:** the first implementation used ENTSO-E with an own client, parser and HTTP layer. It is replaced by the HEnEx and ADMIE ingestion above, with pandas and existing libraries, so the code shrinks; the store, availability module, checks, Open-Meteo ingestion and tests are kept where they still fit.
- AGENTS.md gains a "Where to change what" table (add a data source, add a series) and a "Common pitfalls" section, extended in each later phase.
- **Done when:** unit tests (with hypothesis) cover parsing, time zones, DST and the MTU change; the integration test loads fixtures into Postgres and checks row counts and the "as of" query; `make test-live` passes once, not skipped; the availability doc exists.

### Phase 3: Features, baselines and walk-forward backtesting (done)
- **Two PRs.** First the baselines and the backtest scores (the three baselines, MAE, RMSE and rMAE, Diebold-Mariano, `make backtest`). Then the features, Ridge and the P10-P90 bands. Ridge moved here from Phase 4: only a model that learns can test retraining, tuning and scaling inside the fold.
- **Windows (DEC-021).** Development window 2024-01-01 to 2026-06-30, where models are built and compared. Holdout from 2026-07-01, which stays unseen until Phase 4 picks a model; `epp backtest` refuses a window that ends after 2026-07-01.
- **Built in the second PR.** `epp/features.py` (groups `base`, `weather`, `henex`, `requirements`, `availability`, all read through `read_known_at_issue`; a missing input is NaN), `epp/models/ridge.py` (seven Ridge variants, one pipeline per Brussels hour), `epp/backtest/walk_forward.py` (weekly retraining, penalty chosen on the 28 days before each block), `epp/backtest/bands.py` (P10 and P90 from the model's own errors of the previous 56 days). `epp backtest --models NAME ...` runs Ridge variants besides the baselines (DEC-024).
- `epp/features.py` (with the 96 wall-clock slots of `epp/slots.py`), all built through the "as of" query:
  - Group `base`: the price of the same slot 1, 2 and 7 days before, the mean, minimum and maximum of D-1 and the mean of the last 7 days, the load and RES forecasts of the day (the ISP copy where the forecast file is missing, never a mix within a day), their difference, the weekday, the Greek public holiday flag and the day of the year as a sine and a cosine.
  - Group `weather`: the mean over the six cities of each weather variable, for the hour of the quarter-hour. City means only, no per-city columns. Weather is available only from 2024-03-14, and a day without it is dropped from the training of a weather variant (and takes the EPF naive forecast if it is a forecast day).
  - Group `henex`: the volumes and net imports of D-1 (DEC-022), without `henex.volume.other` and `henex.volume.storage`. Storage is 0 for every day until 2026-04-01, so its scale is meaningless when it starts. It is still ingested.
  - Groups `requirements` and `availability`: the ADMIE requirements (mandatory hydro, commissioning, reserves) and availability (lignite, gas, hydro) of day D.
- `epp/backtest/`:
  - Rolling-origin backtest: retrain weekly, forecast each day D using only data available at the issue time. Calibration window length is a parameter (expanding or rolling).
  - **Nested evaluation:** hyperparameters are tuned only on a validation window before each test window. The test window is never used for tuning.
  - Metrics per horizon step and overall: MAE, RMSE, rMAE vs the EPF naive, pinball loss and P10-P90 coverage for quantiles. Split before/after the MTU change and per year.
  - Diebold-Mariano test of every model against the EPF naive, and of every other Ridge variant against `ridge`, on the same test window (not every pair).
- Baselines: same quarter-hour yesterday, same quarter-hour last week, and the EPF naive (last week for Mon/Sat/Sun, yesterday otherwise).
- **Leakage tests (required):**
  - Perturbing all data after the issue time must not change any feature or prediction for that origin.
  - Every feature row has `available_at <= issue_time`.
  - Scalers and transforms are fitted inside the training fold only.
- `make backtest` target. The report of each PR is committed under `docs/backtests/`.
- **Done when:** the backtest on fixture data runs in under 60 s in CI, and a real backtest over the development window (2024-01-01 to 2026-06-30) produces a results table for the baselines with DM tests.

### Phase 4: Run tracking, the model registry and the models
- **Run tracking and the model registry come first**, before the model comparison. A recipe (for example `lear`) is a model type with its inputs and settings. A version is one trained copy of a recipe: a new one at every retrain, never overwritten.
  - Run tracking in Postgres (DEC-015): each backtest and training run is a row with git SHA, `uv.lock` hash, data window, dataset hash, config, seed and metrics, training time and peak memory. Model artifacts are files on a volume, referenced by checksum.
  - Besides what DEC-015 lists, a run records a data cut-off (`retrieved_at` no later than T), so it can be rerun on the same data. Every daily forecast records its model version.
  - **Built (second part of Phase 4, DEC-027): run tracking for backtests.** `Snapshot(conn, cutoff)` in `store/observations.py` is what `read_known_at_issue` and `read_as_of` take, so a run reads one state of the data (`epp backtest --data-cutoff`, default now). Migration `backtest_runs` adds `backtest_run` (git SHA and dirty flag, `uv.lock` hash, cut-off, data hash, window, duration, peak memory, report folder), `backtest_score` and `backtest_model` (the spec of each model as jsonb). `epp/backtest/provenance.py` computes them and `epp/store/runs.py` inserts them in the same transaction as the report is written, so a failed write records nothing. The report starts with the run id. Not built yet: model artifacts, model versions (they come with the training job), `promote` and the leaderboard.
- A common interface `Model.fit(X, y)` / `predict_quantiles(X, qs)`. Quantiles are sorted after prediction, so they never cross.
- Models (DEC-025):
  - **LEAR** (lasso autoregressive, with the asinh price transform it normally uses) as the benchmark to beat. **Built (first part of Phase 4, DEC-026).** `epp/features_lear.py` builds one wide row per delivery day (hourly means of the price of D-1, D-2, D-3 and D-7 and of the load and RES forecasts of D, D-1 and D-7, and 7 weekday dummies, 247 inputs, all through `read_known_at_issue`). `epp/models/lear.py` fits one model per quarter-hour slot: robust scaling and asinh fitted on the training rows only, `LassoLarsIC` (AIC) for the penalty, then `Lasso` (at most 2500 iterations); the slots that train on the same days share the transformed inputs, the Gram matrix and the noise variance. `lear` trains on 730 days and `lear_short` on 365, and fewer than 300 complete days is an error. The walk-forward is shared with Ridge: the family only supplies its inputs, its minimum of training days, and a fit that returns a predict (`epp backtest --models lear lear_short`). The common `Model.fit` / `predict_quantiles` interface below is still to come; until then the P10 and P90 bands come from past errors (DEC-024).
  - XGBoost and LightGBM. **Built (third part of Phase 4, DEC-028).** `epp/models/trees.py`: one model for all quarter-hours per variant (the group columns and the slot of the day), the price untransformed, the absolute error as objective, fixed settings that are not tuned on a result. Only the number of trees is chosen before each block, by early stopping on the 28 days before it, and the model is refitted on all training days with it. Six variants: `xgboost`, `lightgbm` (group `base`), `xgboost_henex`, `lightgbm_henex` and `xgboost_full`, `lightgbm_full`, all trained on 730 days. The walk-forward, the bands and the missing-input rule are those of Ridge, and the report shows the number of trees per model. **Native quantile objectives are not built:** the P10 and P90 bands come from past errors as for the other models (DEC-024), so the models compare on the same bands. They are the next step if the bands of the trees cover far from 80%.
  - A DDNN (a feed-forward network that outputs a full price distribution). It replaces the LSTM. **Built (fourth part of Phase 4, DEC-029).** `epp/models/ddnn.py` (spec, fixed settings, the Johnson SU quantile and the ensemble, no torch import) and `epp/models/ddnn_net.py` (the network and its training, the only module that imports torch). One network for all 96 quarter-hours with one training row per delivery day and the 247 inputs of LEAR, scaled as LEAR does (`epp/models/scaling.py`, shared, fitted on the training days only). It outputs a Johnson SU distribution per slot and trains on the negative log likelihood: two hidden layers of 256 softplus units, batch norm on the input, dropout 0.1, Adam at 1e-3, batch 32, gradient clipping, at most 1500 epochs, early stopping with patience 50 on a random 20% of the training days, an ensemble of 4 members with their own seeds. The forecast is the average of the members' 10%, 50% and 90% quantiles transformed back: the median is the point forecast and the 10% and 90% are its own band (the first model whose band is not made from past errors; a fallback day gets the band of the EPF naive forecast). `ddnn` trains on 730 days and `ddnn_long` on 1460. torch is the `deep-cpu` or `deep-gpu` group, the CPU is the default device (`EPP_DDNN_DEVICE`).
  - Two pretrained models: TabPFN-2 and Chronos-2. Their licences are checked again when they are added, and a score scope that only holds days after their weights were published tells which days they cannot have seen.
    - **Chronos-2 built (fifth part of Phase 4, DEC-030).** `epp/models/chronos.py` (spec, the pinned weights, the loader and the forecast of one day; torch and `chronos` are imported only when the weights are loaded). `chronos` is not trained and not fine-tuned: for each delivery day the model gets the 8064 quarter-hours (84 days) of prices before it, the `base` columns without the prices as past and known covariates, and returns its P10, P50 and P90 (sorted): the median is the forecast, the band is its own like the DDNN. The walk-forward carries it (`_chronos_fitter`: no fit, one call per day, the fallback of the other models), the weights are `amazon/chronos-2` at the commit that added them (2025-10-30, Apache-2.0), downloaded once to `EPP_DATA_DIR/huggingface` and read offline afterwards, and the device is `EPP_PRETRAINED_DEVICE`. The report states the weights and adds the score scope "from 2025-11-01" for all models, the first days that are certain to be unseen. On the 912 days it scores 16.70 against 18.51 for `lear` and 17.81 for `lightgbm_henex`. TabPFN-2 is built next to it (DEC-031).
    - **TabPFN-2 built (sixth part of Phase 4, DEC-031).** `epp/models/tabpfn.py` (specs, the pinned version 2 weights with their checksum, the loader and the forecast of one day; torch and `tabpfn` are imported only when the weights are loaded). `tabpfn` (the `base` group) and `tabpfn_full` (the groups of `ridge_full`) are not trained: for each delivery day the context is one quarter-hour per hour of the 365 days before it, at most 10,000 rows, and the model returns its P10, P50 and P90 (sorted), the median as the forecast and its own band. The walk-forward carries it like `chronos` (`_tabpfn_fitter`, one call per day) and logs each finished block with the time left. The device is `EPP_PRETRAINED_DEVICE`. `tabpfn` 10.4 needed scikit-learn below 1.10; 10.5 does not, and the pin is lifted (DEC-034). On the 912 days `tabpfn` scores 17.26 against 16.70 for `chronos`; in 2026 `tabpfn_full` scores 16.05 against 17.16, and the mean of the two pretrained models is lower than either (DEC-032).
  - An average of the best models. **Built (seventh part of Phase 4, DEC-032).** `average` is the mean of `chronos` and `tabpfn`, `average_full` the mean of `chronos` and `tabpfn_full` (`epp/models/average.py`; `average()` in `epp/backtest/walk_forward.py` combines the members' forecasts). Equal weights, nothing fitted; the P10, P50 and P90 are each the mean of the members', and a member that fell back on a day is left out. Asking for an average also runs its members, and the report tests it against each. On the 912 days `average` scores 15.92 against 16.70 for `chronos`; in 2026 `average_full` scores 15.82, not clearly better than the 16.05 of `tabpfn_full` alone.
  - A recalibrated band, a larger average and fitted weights were tried on the recorded forecasts and none passed the rule fixed beforehand, so the average and its band stay as they are (DEC-047, `docs/backtests/phase-4-band-and-average.md`).
- torch: the CPU build by default and in CI (`make setup`), the CUDA build with `make setup TORCH=gpu`. The DDNN trains on the CPU by default, because its small network was slower on the GPU (DEC-029). Chronos-2 comes with torch in the same groups (`chronos-forecasting`) and has its own device setting, `cpu` by default.
- `epp report` writes the leaderboard (post-MTU MAE, rMAE, pinball loss, coverage) with Diebold-Mariano tests as Markdown. **Built.** `epp/backtest/leaderboard.py` merges the forecasts of recorded runs with one data cut-off on the days all of them scored, for all of those days, from 2025-10-01 and from 2025-11-01 (`docs/backtests/phase-4-leaderboard.md` and `-2026.md`). It tests every model against `lear`, the EPF naive and the best model; the p-values are not adjusted for the number of tests. Training time and memory are not in it yet. It also scores each model per price regime: negative or zero, ordinary, and spikes above the 95% quantile of the 365 days before the delivery day (DEC-049).
- `epp promote` sets the `production` alias on a model version only if it beats the incumbent with a significant DM test. The alias is a row guarded by a unique index.
- `make backtest-all` target.
- **Done when:** `make backtest-all` produces the leaderboard report with DM tests and each model's training time and peak memory, and it states which models beat LEAR and the EPF naive within the runtime budget (and says so honestly if none do).

### Phase 5: Daily jobs and the scheduler
- `epp forecast --issue-date`: loads the `production` model, builds features as of the issue time, and writes one `forecasts` row per quarter-hour with `p10/p50/p90`, `model_version`, `issued_at` and a `fallback` flag. A rerun for the same issue date and model replaces its rows in one transaction (forecasts are derived output, not raw data). If an input is missing or the model cannot load, it writes the EPF naive forecast with `fallback` set and logs an error.
- `epp score --day`: after day D prices are published, writes realised MAE, rMAE and interval coverage to `forecast_scores`.
- **Built (first part): `epp forecast --day D --model NAME` and `epp score --day D`** (`epp/jobs/`, `make forecast`, `make score`; migration `forecasts` adds `forecast_run`, `forecast` and `forecast_score`). Only the models that need no fit and have their own band are supported (`chronos`, `tabpfn`, `tabpfn_full`, `average`, `average_full`), so there is no training job, model registry or `promote` yet: the model is named on the command line. The forecast runs the backtest's code. Every model of that computation is stored and scored, not only the asked one (DEC-062). A model that fails gives the EPF naive forecast with `fallback` set. Only a live forecast is scored, one stored before the gate closure of its day, and it is never replaced by one that is not live. Not built then: `epp train`, the Dockerfile, the scheduler and `make up`.
- **Built (second part): the daily run in Docker** (DEC-050 to DEC-052). `ml-python/Dockerfile` (CPU by default, a GPU build as an override), `deploy/crontab` with supercronic, `epp daily` (`jobs/daily.py`), the compose service `jobs` (4 CPUs, 3 GB, read-only, no capabilities), the database role `epp_jobs` with its password as a file secret, `make up`, `down` and `jobs-run`. Measured: `average_full` on 4 CPU threads of a desktop takes 19 minutes and 1.7 GB; on the home server's laptop CPU it will take longer and is not measured. Not built: `epp train`, the two Docker networks of Phase 7 and alerts.
- `epp train`: the weekly retrain. A Postgres advisory lock allows one run at a time.
- **Built (third part): where the pretrained models run** (DEC-053). `EPP_FORECAST_ON=local|desktop|colab` in the daily job, with the local forecast as the fallback. It takes several places in the order to try, such as `colab,desktop` (DEC-066). The rest of the run stays on the home server. On the desktop the worker is a container with its own SSH server (DEC-067). Not measured: the desktop from the server and the built Colab path.
- `ml-python/Dockerfile`: `uv sync --locked`, non-root user, digest-pinned base image.
- Scheduler: supercronic in the ml-python image, with `deploy/crontab` (ingest through the day, forecast at the issue time, score after publication, train weekly), as a compose service next to Postgres.
- `make up` target (compose with Postgres, migrate and the scheduler).
- **Done when:** in compose, the scheduled forecast writes the next day's rows, a rerun leaves the same row count, and integration tests cover forecast, the fallback path, score and the training lock.

### Phase 6: Export and static site
- **Built (first part): `epp export --output DIR [--with-actuals]`** (`epp/jobs/export.py`, `make export`) writes `live-index.json`, one `live-<name>-<year>.json` per model of the daily run with every stored day, `scores.json` for all of them and `status.json` for `average_full` (provisional), and `leaderboard.json` from the backtest runs named with `--leaderboard-run`. Without `--with-actuals` no actual price is written, fallback days included.
- **Built (chart files, `epp/jobs/charts.py`):** `market-recent.json` (every series, last 60 delivery days, 15 minute), `market-daily.json` (one row per day from 2020-11-01, only with `--with-actuals`), `market-YYYY-MM.json` with `market-months.json` (every series by month), `plants.json` (the available capacity of each unit per day) and, from the backtest runs, `model-<name>-<year>.json`, `models-index.json` and `model-errors.json`.
- `epp export`: versioned JSON (a schema version in every file) for recent prices with forecasts and the P10-P90 band (each day with `issued_at`, the information cut-off, `made_at`, when the forecast was stored, and `live`, whether that was before the day's prices were published), daily scores, the leaderboard, and data status (last ingest, fallback days). Written atomically to an output directory, and validated against the JSON Schemas in `schemas/`.
- **One web app, no separate admin dashboard.** The actual-price line is a switch in `epp export`. Whether the public site shows it is decided at the start of this phase.
- `frontend/` (Vite, TypeScript strict, eslint, committed lockfile, audit in CI): actual vs forecast with the band, the leaderboard, recent live scores, the feature/driver view, and attribution for HEnEx, ADMIE and Open-Meteo. It reads only the exported JSON.
- **Built (the site, ahead of the export):** the JSON Schemas in `schemas/` (`live`, `live-index`, `scores`, `leaderboard`, `status`, each with `schema_version` and `generated_at`) and `frontend/`: for a chosen delivery day, the cheapest and most expensive hours in words and figures, then a chart with the P10-P90 band and the actual price when the file has it (DEC-035, DEC-059); below, the recent average miss, data status with a stale-data line, and the attributions; the leaderboard is in the models view; a fallback day is flagged on that day. It is tested against invented fixtures, with a Playwright smoke test of the web image (DEC-045) that includes an axe scan in light and dark, and the CI job `site` runs it.
- **Built (the chart-led site, DEC-059):** six views, each loaded when opened: forecast, prices, power mix, inputs, drivers and models, drawn with Apache ECharts, with zoom, linked charts, heatmaps, candles and scatter plots. The forecast view draws the real price and the forecasts in one chart, for the latest days or for January to June 2026, and never a forecast made afterwards next to the real price. It is tested against invented fixtures of the market and model files.
- **Built (the full history, DEC-063):** any range of days in the forecast, mix, inputs, drivers and models views, loaded by month and by model year; RMSE and R2 in the ranking; a view of the availability per plant and one that documents the data files.
- **Built (every model live, DEC-064):** every stored forecast of every model, the past ones too, and the live scores of each, with a ranking over the days that all of them were scored on.
- **Open:** whether the public site shows the actual price stays open: `actual` is optional in the schema and the site works with and without it.
- **Done when:** the export test validates against the schemas; the frontend builds and its tests pass against fixture JSON validated by the same schemas; a Playwright smoke test loads the built site.

### Phase 7: Deploy (self-hosted behind Cloudflare, DEC-019)
- **Host:** the maintainer's own always-on machine, with Docker Compose. Automatic OS security updates, an up-to-date Docker engine, full-disk encryption, and the compose project under a non-admin user. Data lives on the pool with free space.
- **Exposure:** a remotely managed Cloudflare Tunnel (`cloudflared` container, outbound connections only) with one public hostname that routes to the static file server. No inbound port is opened on the router or the host firewall, and no other service is routed through the tunnel. The tunnel token is a Docker secret (a file readable only by its owner), never an environment variable in the compose file or in git.
- **Network isolation:** two Docker networks. `edge` holds `cloudflared` and the static server; `internal` (with `internal: true`, so no internet route) holds Postgres and the jobs, except that the jobs container also has egress to fetch HEnEx, ADMIE and Open-Meteo. The static server and `cloudflared` cannot reach Postgres. Postgres publishes no port on the host in production.
- **Static server:** an unprivileged web server image pinned by digest, serving the built site and the export volume, mounted read-only. Read-only root filesystem, non-root user, `cap_drop: [ALL]`, `no-new-privileges`, memory and process limits, only `GET` and `HEAD`, no directory listing. Security headers: CSP (`default-src 'self'`), `X-Content-Type-Options`, `Referrer-Policy`, `Permissions-Policy`, `frame-ancestors 'none'`; HSTS is set where TLS ends (Cloudflare), not by this server.
- **Built (the static server, DEC-045):** the `web` service of `deploy/docker-compose.yml` on the `edge` network, published on 127.0.0.1 only. The tunnel, TLS and HSTS are not set up. When `cloudflared` joins `edge`, decide whether the loopback port stays.
- **Built (the daily run on Coolify, DEC-054):** [deploy/coolify/](../deploy/coolify/README.md). Coolify builds the images on the home server from the public repository, the passwords are Coolify variables, and the web server is on 127.0.0.1:8092 behind Tailscale. Images built by CI, Docker secrets for the owner password, the tunnel and alerts are not built.
- **Cloudflare settings:** always HTTPS, minimum TLS 1.2, the free managed WAF rules, a rate-limiting rule, Bot Fight Mode, caching of the JSON with a short TTL. A Cloudflare API token, if one is needed, is scoped to that one zone and tunnel.
- **Jobs and database:** the ml-python image runs as non-root with a read-only root filesystem and only its data, models and logs volumes writable; no Docker socket mounted. Postgres uses `scram-sha-256`; the jobs connect as a role that can read and insert but owns nothing, and migrations run as a separate owner role. Passwords are Docker secrets.
- **Images and updates:** on merge to `main`, CI builds the ml-python image, scans it (Trivy) and pushes it to GHCR; the host pulls a tagged release by digest. Dependabot or Renovate keeps base images and compose digests current. No image is built on the host.
- **Alerting:** each job pings a free dead-man's switch on success, so a failed or missed job raises an alert.
- **Public data:** before the site goes public, settle which data it may show. The HEnEx terms prohibit republishing their data without consent, so the actual-price line needs consent or a source that allows reuse; our own forecasts and scores are ours to publish.
- The README gains run instructions, a hardening checklist matching this section, and the thesis vs new results.
- **Done when:** on the maintainer's machine, `docker compose up` runs the daily cycle end to end and the site shows tomorrow's forecast through the tunnel; an external port scan of the machine's public IP finds nothing open; a header check passes on the site; the static server cannot connect to Postgres; after the database is dropped, `make migrate` and a full re-ingest rebuild it; a stopped scheduler raises an alert.

### Later (not in scope now)
- A read-only public API or an MCP server (`get_prices`, `get_forecast`) if a real consumer appears, drift reports, S3-compatible artifact storage.

## Working with agents

- A **brief per phase** is written from this plan: files, interfaces, done checks, AGENTS.md rules. An implementer agent builds it on the phase branch.
- **Every diff is reviewed** against this plan and AGENTS.md, and the phase's `make` checks are run, before a phase counts as done. Agent reports are not proof.
- **Independent review:** before a phase PR is opened, a separate reviewer agent that did not write the code reviews the whole branch against `main`, including any fixes made after an earlier review. Its findings are fixed in new commits.
- Parallel work only when files don't overlap (Phase 4 model families, each in its own module and test file). Phases 1-3 are sequential.
- **Never delegated:** destructive git operations, leakage review in Phase 3, the availability rules in Phase 2, choosing the production model, anything that pushes or posts.

## Decisions

Recorded with their reasons in [decisions.md](decisions.md): DEC-001 (Python owns ML) to DEC-026 (LEAR). DEC-001, DEC-006 and DEC-011 are superseded by DEC-013, DEC-014 and DEC-016. New decisions are added there, not here.

## Open questions

- Gas (TTF) and carbon (EUA) prices drive Greek prices, but no free, clean source is known. Worth looking for one in Phase 3, or skip?
- A LICENSE for the public repo (MIT, or none)?
- Whether the public site shows the actual-price line (the HEnEx terms prohibit republishing their prices): decided at the start of Phase 6. The line itself is a switch in `epp export`. Also whether to retire the old pythonanywhere demo.

## Verification (end to end)

1. `make verify` green on a fresh clone, and CI green on each phase PR.
2. `make test-integration`: fixtures into a disposable Postgres, the "as of" query, features, then a backtest on that window. `make test-live` does the same with a real 3-day ingest.
3. Leakage tests pass, and `docs/data-availability.md` matches the availability rules in code.
4. `make backtest-all` over the development window (2024-01-01 to 2026-06-30) produces the leaderboard report with DM tests, stating which models beat LEAR and the EPF naive on post-MTU MAE.
5. In compose, the scheduled `epp forecast` writes 92-100 rows for tomorrow with p10 <= p50 <= p90, and `epp export` writes JSON that validates against the schemas; after publication, `epp score` writes the day's score.
6. The Playwright smoke test on the built site, the header check, a rebuild from the sources, and an alert from a stopped scheduler.
