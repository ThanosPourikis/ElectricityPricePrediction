# AGENTS.md

Electricity Price Prediction: forecasting the Greek day-ahead electricity price. The repo is a rewrite of a 2021 thesis, built phase by phase. Python owns all ML (`ml-python/`, package `epp`). The plan, decisions and phases are in [docs/PLAN.md](docs/PLAN.md), which is the source of truth: update it in the same PR as any change of direction.

## Layout (today)

```
ml-python/   uv project, package epp in src/epp/, tests in tests/, scripts/record_fixtures.py
  src/epp/   config, logging, cli, timegrid, slots, features, errors; ingest/ (henex, admie,
             openmeteo, web, ratelimit, availability, checks, pipeline); store/ (db, observations, runs);
             models/ (ridge, lear, trees, scaling, ddnn, ddnn_net, chronos); backtest/ (baselines, metrics, bands, walk_forward, provenance, run)
db/          migrations/ (dbmate, plain SQL; the only place tables are created)
deploy/      docker-compose.yml (dev Postgres and the migrate job), .env.example
docs/        PLAN.md (plan), decisions.md (decision log), archive/ (notes from the thesis)
Makefile     task runner (`make` lists the recipes)
```

The target layout (frontend, schemas, the scheduler in deploy) and the architecture (scheduled batch jobs, Postgres, a static site) are in docs/PLAN.md. Directories are added in the phase that first needs them.

## Commands

Develop inside WSL (Ubuntu) with the checkout on the Linux filesystem, not under `/mnt/c`. Run from the repo root. Needs `make` and `uv`; Docker (Desktop with WSL integration) for the database and the integration tests. LightGBM needs the OpenMP runtime on Linux (`sudo apt install libgomp1`; the WSL Ubuntu here did not have it).

- `make setup`: install locked dependencies and the pre-commit hooks. `TORCH=cpu` (default) installs the CPU build of torch (group `deep-cpu`, about 210 MB, what CI uses), `make setup TORCH=gpu` the CUDA build (group `deep-gpu`, about 3 GB). Every recipe syncs to the same groups, so set `TORCH=gpu` in your shell for all of them: a recipe without it syncs back to the CPU build. A plain `uv run` outside make does the same, so add `--no-default-groups --group dev --group deep-gpu`.
- `make lint`: ruff check, ruff format --check, mypy
- `make fmt`: apply formatting and autofixes
- `make test`: unit tests with coverage (no Docker)
- `make test-integration`: tests against a disposable Postgres (Testcontainers) migrated by the pinned dbmate image
- `make test-live`: real ingest of the last 3 delivery days from HEnEx, ADMIE and Open-Meteo; needs Docker and the network
- `make audit`: `uv audit` on the locked dependencies (fails on any known vulnerability)
- `make lint-workflows`: actionlint and zizmor on `.github/workflows`
- `make verify`: everything CI runs (lint, test, test-integration, audit, lint-workflows). Run it before every push.
- `make migrate`: start the dev database (`deploy/docker-compose.yml`) and apply `db/migrations`. Needs `deploy/.env` (copy `deploy/.env.example`).
- `make ingest SOURCE=all|henex|admie|openmeteo START=YYYY-MM-DD END=YYYY-MM-DD`: migrate, then ingest the delivery days `[START, END)`
- `make backtest START=YYYY-MM-DD END=YYYY-MM-DD MODELS="ridge ridge_full"`: score the baseline forecasts and the Ridge, LEAR, tree, DDNN and Chronos-2 variants named in `MODELS` (default none, see `SPECS` in `models/__init__.py`) on the delivery days `[START, END)` (defaults 2024-01-01 and 2026-07-01, no `migrate`); writes `report.md` and `forecasts.csv` to a new folder `EPP_DATA_DIR/backtests/<START>_<END>_<UTC time>/`, so a rerun never replaces a result. `END` after 2026-07-01 is refused (DEC-021). Needs `make migrate` first: every run is recorded in `backtest_run`, `backtest_score` and `backtest_model` (git SHA and dirty flag, `uv.lock` hash, data cut-off and data hash, window, duration, peak memory, scores, model configs, DEC-027), and the report starts with the run id. `CUTOFF=2026-12-15T17:00:00+02:00` (`--data-cutoff`, a time zone is required, default now) reads only data retrieved by then, so a rerun with the same cut-off scores the same data.
- `uv --directory ml-python run epp info`: run the CLI

Settings come from `EPP_*` environment variables or `ml-python/.env` (copy `ml-python/.env.example`). The `.env` file is read from the working directory, and the commands above run in `ml-python/`.

## Where to change what

- **Add a series:** add a row to `series` in a new migration (never edit an applied one). For an ADMIE series also add its file category to `CATEGORIES` in `ingest/admie.py` (its series ids, a parser that returns `dict[str, Vintage]`, and `before_gate` if only the versions before the gate closure may be used; a new fuel or plant goes in the unit map) and a rule in `ingest/availability.py`; for a HEnEx volume series add its routing in `ingest/henex.py`; for weather change `CITIES` or `VARIABLES` in `ingest/openmeteo.py` (a test checks they match the migration).
- **Add a data source:** a fetcher and a parser in `ingest/<source>.py` (parser separate from the fetcher, input is the raw file or response; HTTP goes through `ingest/web.py`), the host's request budget in `HOST_RATES` in `ingest/ratelimit.py`, an availability rule in `ingest/availability.py`, checks in `ingest/checks.py`, a flow in `ingest/pipeline.py`, a `--source` choice in `cli.py`, recorded fixtures with attribution in `tests/fixtures/README.md`.
- **Change an availability rule:** only `ingest/availability.py`. Rows already stored keep their old `available_at`, and re-ingesting identical data inserts nothing, so record in `docs/decisions.md` how stored rows are handled.
- **Add a migration:** a new file in `db/migrations/` with `-- migrate:up` and `-- migrate:down` (dbmate), named `YYYYMMDDHHMMSS_name.sql`. Python never creates or alters tables. Test it with `make test-integration` (it runs the real migrations, and down then up).
- **Bump the Postgres or dbmate image:** only `deploy/docker-compose.yml`; the integration tests read the image references from it.
- **Read model inputs or prices:** through a `Snapshot(conn, cutoff)` (`store/observations.py`), never a bare connection, so a run reads one state of the data. Writers and `stored_versions` keep the connection.
- **Add a feature:** a column in the `Group` of `GROUPS` in `features.py` and its computation in that group's builder. Read inputs only through `read_known_at_issue`; a missing input is NaN. **Add a feature group:** a `Group`, a builder in `_BUILDERS`, and the group in the `SPECS` that use it. **Add a Ridge variant:** one line in `SPECS` in `models/ridge.py`. **Add a LEAR variant:** one line in `SPECS` in `models/lear.py`; **add a tree variant** (`xgboost`, `lightgbm`; the settings are constants in `models/trees.py`, fixed and not tuned on a result): one line in `SPECS` in `models/trees.py`; **add a DDNN variant:** one line in `SPECS` in `models/ddnn.py` (the settings are constants there, fixed and not tuned on a result); its inputs are in `features_lear.py` (one wide row per day, 247 columns), not in `GROUPS`. **Chronos-2** is one `ChronosSpec` in `SPECS` in `models/chronos.py` (its feature groups; the price columns are never covariates). A new pretrained model needs its own pinned revision, licence check and entry in the README. Extend the leakage tests (`tests/test_leakage.py`, `tests/history.py`) for each new input series.

## Common pitfalls

- Naive datetimes. Every datetime is timezone-aware; the store rejects naive ones.
- The delivery day is a Brussels (SDAC market time) day, not an Athens day. The boundary differs by one hour. Use `epp.timegrid`.
- DST days have 92 or 100 quarter-hours (23 or 25 hourly values). Never assume 96 or 24 rows per day.
- Prices before 2025-10-01 are hourly; from that day they are 15 minute. Parsers keep the document's resolution; expansion to 15 minutes is explicit (`expand_to_quarter_hours`).
- HEnEx and ADMIE file times are Brussels wall-clock labels, while ADMIE `file_published` is Athens time. Never mix them: `file_published` is converted from Athens, `DELIVERY_MTU` and the ADMIE positions are localised in Brussels.
- HEnEx rows include border assets (GR-IT, IT-GR, GR-BG, BG-GR) that carry a neighbouring zone's price. The price is the `LOAD` and `SUPPLY` rows, which always agree.
- A daily value (the ADMIE availability per fuel) is one row at the start of the Brussels delivery day whose `resolution_minutes` is the length of that day (1380, 1440 or 1500). The database allows only 15, 30, 60 and these three.
- The unit to fuel map (`FUEL_BY_UNIT` in `ingest/admie.py`) is a constant. A unit that is not in it fails the availability file with its name, so a new or renamed plant is noticed and added by hand.
- The ADMIE requirements and availability files are only downloaded for the versions published before the gate closure (13:00 Athens on D-1). A day whose versions are all later counts as published, not missing.
- The HEnEx volumes are Sell minus Buy by classification (load: Buy minus Sell), borders are imports minus exports, and any row that fits none goes to `henex.volume.other` with a warning. An interval with no row for a series is 0, not a gap.
- ADMIE has two layouts: a 4-row sheet with 48 half-hours up to 2025-09-30 and a 2-row sheet with 96 quarter-hours from 2025-10-01. Both have a blank spacer column, so read the positions from the header numbers, never from the column index.
- ADMIE gives one value per position on DST days (new layout: always 96 positions). The nonexistent spring hour is dropped and the value of the repeated autumn hour is stored for both occurrences.
- A day with no file is a warning until it is overdue (the day's publication lead plus 24 hours), then an error (`MissingDataError`) for 7 days; an older gap is a source gap and only a warning. `epp ingest --source all` runs every source and exits non-zero naming the failed ones.
- ADMIE `file_published` has minute resolution and is in the stored key, so only the highest `_NN` upload per day and minute is kept.
- ADMIE answers HTTP 200 with an HTML page instead of JSON when it is busy, so the listing is retried. Its firewall refuses a request that follows the previous answer by about half a second (HTTP 403), so `HOST_RATES` spaces ADMIE requests 3 seconds apart, listing calls included. Never add a pause of your own or bypass `get`.
- Request budgets are per host in `ingest/ratelimit.py` (`pyrate-limiter`, counts in `EPP_DATA_DIR/rate_limits.sqlite`), so the hourly and daily budgets hold across separate `epp ingest` runs. Short waits block. A budget used up for more than 2 minutes, or an HTTP 429 with a longer `Retry-After`, raises `RateBudgetExhaustedError` naming the budget and when it is free; the run stops after the files it wrote and a rerun continues (ingest is idempotent). Deleting the SQLite file forgets the counts.
- Open-Meteo counts weighted calls: 600 a minute, 5,000 an hour, 10,000 a day (https://open-meteo.com/en/pricing). A request for 6 cities counts as 6 calls (`CALLS_PER_REQUEST`), so a run costs 6 calls and our budget (480, 4,000 and 8,000, about 80%) allows about 660 runs an hour. The page does not document the location weighting; a backfill on 2026-12-14 hit the hourly limit, so one call per location is assumed.
- A source file that does not fit its listing or fails the ingest checks (ADMIE published `20210721_ISP1DayAheadLoadForecast_02.xlsx` with the data of 2021-07-18) is skipped, logged with its name and counted. If its day is overdue by more than 7 days (`GAP_ERROR_WINDOW`) it is a warning, otherwise the run fails at the end, after the other files are written.
- The HEnEx yearly archives are 15 to 30 MB. They are cached under `EPP_DATA_DIR` (gitignored `data/`) and downloaded once. The current year has no archive and is read from the daily page.
- Never UPDATE or DELETE `observation` rows. A revision is a new row with a later `available_at`.
- Weather must be as issued. Never use the Historical Forecast or Previous Runs API, or observed or reanalysis data, as forecast inputs.
- Open-Meteo runs not yet published (or older than 2024-03-14) answer HTTP 400. Recent ones are skipped with a warning; older ones are an error.
- Model inputs are read only through `store.observations.read_known_at_issue`, which applies each day's issue time. A feature or baseline that reads `observation` any other way can see data published after the issue time.
- A feature that needs a series that is missing gives NaN for the day, and a Ridge, LEAR, tree, DDNN or Chronos-2 forecast of that day is the EPF naive (counted as a fallback day). Never fill it (a missing value in the context of Chronos-2 is passed as NaN, which the model masks). The first block of a Ridge or tree variant needs 90 complete training days, and of a LEAR or DDNN variant 300 (more days than its 247 inputs; `TooFewTrainingDaysError`): weather exists only from 2024-03-14, so a weather variant needs a window that starts about 5 months after that (forecasts start 56 days before the window, for the bands).
- torch is imported only by `models/ddnn_net.py`, when a DDNN is fitted (`models/ddnn.py` holds the spec, the settings and the quantile maths without it), so the CLI, an ingest and a backtest without `ddnn` never load it, and `--models ddnn` without torch fails with a message. Keep it that way: a test imports `epp.cli` and checks `sys.modules`.
- The DDNN has its own P10 and P90 (its distribution's quantiles), not the quantiles of its past errors. A fallback day has none and gets the band of the EPF naive forecast (`backtest/bands.py`). Its device is `EPP_DDNN_DEVICE` (default `cpu`), recorded in `backtest_model`. Chronos-2 has its own band the same way.
- Chronos-2 (`models/chronos.py`) is not trained: each day is forecast from the 8064 quarter-hours (84 days, positions in the frame, so it is exact over a clock change) before it, with the `base` columns without `price_*` as past and known covariates. The history it asks for is 85 days (`ChronosSpec.first_train_day`) because 84 days hold only 8060 quarter-hours around the spring change; fewer than 8064 rows before a block is a `TooFewTrainingDaysError`. Its P10, P50 and P90 are sorted, the median is the forecast and the band is its own, like the DDNN. Never change the context so it reaches into the delivery day: `tests/test_chronos.py` and the leakage test check where it ends.
- The Chronos-2 weights are `MODEL` at `REVISION` (a commit hash, never `main`), downloaded once to `EPP_DATA_DIR/huggingface` on first use, without a token and with the hub's telemetry off (`load_pipeline`); with the file in the cache the loader sends no request (`local_files_only`). torch, `chronos` and `transformers` are imported only inside `load_pipeline` (a test imports `epp.cli` and checks `sys.modules`), so the CLI and a backtest without `chronos` never load them. Its device is `EPP_CHRONOS_DEVICE` (default `cpu`, separate from `EPP_DDNN_DEVICE`: Chronos-2 is much faster on a GPU, the DDNN is not). `backtest_model` records the weights, the commit, the package version, the context and the device. The weights were published on 2025-10-30, so only the scope "from 2025-11-01" is certainly unseen. The one test with the real weights runs only when they are in `EPP_DATA_DIR/huggingface` and is skipped otherwise.
- The bands need the model's forecasts of the 56 days before the window, so `compute_forecasts` forecasts from 56 days before `START`. Those days are not scored or written.
- The target of day T is read at the issue time of T+1 (`training_targets`), never as the latest vintage.
- Secrets never reach logs or exceptions: only `SecretStr` settings are masked, so never put a credential in a URL that is logged.

## Rules

- Read [docs/decisions.md](docs/decisions.md) before reopening a recorded decision. Record each new consequential choice there; ML decisions cite backtest evidence.
- Update together: a change of direction updates `docs/PLAN.md` (and `docs/decisions.md` if it changes a decision) in the same PR. A new setting updates `ml-python/.env.example`. A new command updates the `Makefile`, this file and the README.
- Pre-production: nothing is deployed yet. Do not add compatibility shims, aliases, fallbacks or migrations kept only to preserve old behaviour or the 2021 code. Change to one intended design and update code, tests and docs together. Real resilience (retries, fallback forecasts on missing inputs) is not a shim.
- uv only: no pip, no `requirements*.txt`. Commit `uv.lock`.
- Python: mypy strict, ruff clean, pydantic-settings for config, `pathlib`, `zoneinfo`, timezone-aware datetimes only.
- No `print`. Log through `epp.logging` (configured once at the entry point). No bare `except` and no swallowed exceptions.
- No data leakage: features use only data available at issue time, and every row carries `available_at`. Fit scalers and transforms inside the training fold only.
- Never commit data, models, logs or secrets. `.env` is gitignored; only `.env.example` is committed. Secret settings are `SecretStr`.
- Test fixtures live under `ml-python/tests/fixtures/` and stay small.
- Add only the dependencies, directories and `make` targets the current phase uses (YAGNI).
- Conventional Commits. One PR per phase, squash merge. No AI attribution in commits or PRs.
- No em dashes in any written text (a pre-commit hook rejects them).
