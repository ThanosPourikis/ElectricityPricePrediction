# Electricity Price Prediction

Day-ahead electricity price forecasting for Greece. The project is being rewritten phase by phase: a Python forecasting core that runs as scheduled batch jobs on Postgres, then a static site that shows the forecasts. Progress and decisions are tracked in [docs/PLAN.md](docs/PLAN.md).

New here? [How it works](docs/how-it-works.md) explains what has been built, in plain language.

The original 2021 thesis code and results are at tag [`1.0.0`](https://github.com/ThanosPourikis/ElectricityPricePrediction/tree/1.0.0).

## Results

Mean absolute error (MAE) of the forecasts issued at 10:00 Athens time on the day before, for the 181 delivery days from 2026-01-01 to 2026-06-30:

| Forecast | MAE (EUR/MWh) | against the simple rule |
|---|---|---|
| `average_full` (mean of Chronos-2 and TabPFN-2) | 15.82 | 36% lower |
| TabPFN-2, all inputs | 16.05 | 35% lower |
| Chronos-2 | 17.16 | 31% lower |
| LightGBM, all inputs | 18.15 | 27% lower |
| LEAR (the usual benchmark) | 19.48 | 21% lower |
| EPF naive (the simple rule: repeat an earlier day) | 24.77 | |

The full tables, with the bands and the significance tests, are in the [leaderboard of 2026](docs/backtests/phase-4-leaderboard-2026.md) and of [2024-01-01 to 2026-06-30](docs/backtests/phase-4-leaderboard.md). These days were used to compare the models, so the numbers can be slightly optimistic. The days from 2026-07-01 are kept for one final test, which has not been run.

### Next to the 2021 thesis

The MAE that the thesis reported in October 2021, in EUR/MWh, from its [screenshots](https://github.com/ThanosPourikis/ElectricityPricePrediction/tree/1.0.0/static):

| 2021 model | validation | test (the last 7 days) |
|---|---|---|
| Linear | 9.5 | 38.9 |
| KNN | 6.2 | 32.2 |
| XGBoost | 5.4 | 42.0 |
| LSTM | 10.2 | 27.6 |
| Hybrid LSTM | 6.3 | 42.3 |

- **The validation numbers are not forecast errors.** The split was random, so the hours used for validation lie between hours the model was trained on. On the 7 days after the training data the same models missed by three to eight times as much.
- **The test numbers cannot be compared with ours either:** one week against 181 days, another price level (autumn 2021 was the start of the energy crisis), hourly prices against 15-minute ones, and no simple rule scored on the same week.

What changed is the method: every forecast now uses only what was known when it was issued, the models that we train are refitted as time moves on, and every score stands next to a simple rule on the same days.

## Quickstart

Develop inside WSL (Ubuntu) or on Linux or macOS. Prerequisites: `make` and [uv](https://docs.astral.sh/uv/). LightGBM also needs the OpenMP runtime on Linux (`sudo apt install libgomp1`). Run `make` to list the recipes.

```sh
make setup
make verify
uv --directory ml-python run epp info
```

`make setup` installs the CPU build of torch (about 210 MB), which the DDNN, Chronos-2 and TabPFN-2 models need (with `chronos-forecasting` and `transformers`, about 110 MB more, and `tabpfn`, about 60 MB more with the libraries it brings) and CI uses. On a machine with an NVIDIA GPU the CUDA build (torch 13.2, about 3 GB with the NVIDIA libraries) is `make setup TORCH=gpu`. Set `TORCH=gpu` in your shell (`export TORCH=gpu`) so that every later `make` recipe keeps the same build: a recipe run without it syncs to the CPU build again. Outside make, give uv the groups as well (`uv --directory ml-python run --no-default-groups --group dev --group deep-gpu ...`), because a plain `uv run` replaces the GPU build by the CPU one. The DDNN trains on the CPU unless `EPP_DDNN_DEVICE=cuda`: its network is small, and on the CPU it was faster than on the GPU (DEC-029). The two pretrained models share a setting, `EPP_PRETRAINED_DEVICE` (default `cpu` so that every machine works, `cuda` is much faster on a GPU), because the DDNN and they do not agree on the best device.

## Configuration

Settings are read from `EPP_*` environment variables or from `ml-python/.env`. Copy the example and edit it:

```sh
cp ml-python/.env.example ml-python/.env
```

The `.env` file is read from the working directory, so the commands above (which run in `ml-python/`) pick it up. It is gitignored.

## Dev database and data ingestion

Needs Docker. Create the database password and apply the migrations:

```sh
cp deploy/.env.example deploy/.env      # set POSTGRES_PASSWORD
make migrate                            # Postgres 19 on 127.0.0.1:55432, then dbmate up
```

Put the same password in `EPP_DATABASE_URL` in `ml-python/.env` (see `ml-python/.env.example`). Then ingest the delivery days `[START, END)`:

```sh
make ingest SOURCE=openmeteo START=2025-10-25 END=2025-10-27
make ingest SOURCE=all START=2025-10-25 END=2025-10-27   # henex, admie and openmeteo
```

Ingesting the same data again inserts nothing. `make test-integration` runs the integration tests against a disposable Postgres (Testcontainers). `make test-live` runs a real 3-day ingest of all three sources. The HEnEx yearly archives are cached under `EPP_DATA_DIR` (default `data/`, gitignored).

## Backtest

Score the three baseline forecasts (yesterday, last week and the EPF naive, each issued at 10:00 Athens time on the day before) and, with `MODELS`, Ridge variants (`ridge`, `ridge_long`, `ridge_weather`, `ridge_henex`, `ridge_requirements`, `ridge_availability`, `ridge_full`), the LEAR benchmark (`lear`, trained on 730 days, and `lear_short`, on 365), the tree models (`xgboost` and `lightgbm` on the `base` group, `xgboost_henex` and `lightgbm_henex` with the HEnEx volumes, `xgboost_full` and `lightgbm_full` with every group, all trained on 730 days) the DDNN (`ddnn`, trained on 730 days, and `ddnn_long`, on 1460; it needs the torch of `make setup`), the pretrained Chronos-2 and TabPFN-2 (`chronos`, `tabpfn` and `tabpfn_full`, not trained here, see below) and their equal-weight averages (`average` and `average_full`, see below) on the delivery days `[START, END)`. It reads the ingested prices, so it needs the database from the section above, but it does not migrate it: run `make migrate` once first, because every run is also recorded in the tables `backtest_run`, `backtest_score` and `backtest_model`:

```sh
make backtest START=2024-01-01 END=2026-07-01   # these are the defaults, the baselines only
make backtest START=2026-01-01 MODELS="ridge ridge_full lear xgboost ddnn chronos tabpfn average"   # also a Ridge variant, LEAR, a tree model, the DDNN, Chronos-2, TabPFN-2 and their average
make backtest START=2026-01-01 CUTOFF=2026-12-15T17:00:00+02:00  # only data retrieved by then
```

A Ridge, tree or TabPFN-2 variant needs at least 90 complete training days (a LEAR or DDNN variant 300; TabPFN-2 counts them in the 365 days before each block) before START minus 56 days (the warm-up of the bands), and some series begin late: there is no weather before 2024-03-14, and requirements and availability cover only the days you ingested. `chronos` needs 84 days of prices before each day (and the run starts 56 days before START for the bands): a START too early stops it the same way. A START too early for a variant stops the run with an error that names the variant and the block.

The report (MAE, RMSE and rMAE per scope, MAE per hour, pinball loss and P10-P90 coverage, fallback days, the penalties of the Ridge models, the inputs kept by the LEAR models, the number of trees of the tree models (minimum, median and maximum, so a model that reaches the upper limit of 2000 shows), the epochs of the DDNN (the same, upper limit 1500), training days, the weights of Chronos-2 and TabPFN-2, Diebold-Mariano tests, with each average against its members; the scores also have the scope "from 2025-11-01", see below) and the forecasts with their P10 and P90 are written to `EPP_DATA_DIR/backtests/<START>_<END>_<UTC time>/`, with the time as `YYYYMMDDTHHMMSSZ`, so a rerun never replaces an earlier result. The first line of the report names the run id, the git commit (with "dirty" if the working tree had changes), the data cut-off and the first 12 characters of the data hash. The run row also has the hash of `uv.lock`, the window, the duration and the peak memory, and the score and model rows have the scores of the report and the settings of each model. `--data-cutoff` (`CUTOFF` in make) takes a time with a time zone and defaults to now: the run only reads values retrieved by then, so it reads the same data even while an ingest is writing, and a rerun with the same cut-off on the same code gives the same data hash and the same scores. An END after 2026-07-01 is refused: the days from then on are a holdout that stays unseen until Phase 4 picks a model.

The band of every model is its forecast plus the 10% and 90% quantiles of its own errors in the 56 days before, except the DDNN, Chronos-2 and TabPFN-2: they forecast a distribution, so their band is their own 10% and 90% quantiles (the median is the forecast), and on a day that fell back to the EPF naive forecast it gets the band of the EPF naive forecast. The report says which models have their own band.

### Leaderboard

`make report` (`epp report`) ranks the models of recorded runs: it merges their forecasts on the days all of them scored (it says which days are excluded and why) and writes `leaderboard.md` to `EPP_DATA_DIR/leaderboards/<UTC time>/`, with MAE, rMAE, pinball loss, P10-P90 coverage and Diebold-Mariano tests against `lear`, `epf_naive` and the best model, for all common days, from 2025-10-01 and from 2025-11-01, and the errors per price regime (negative or zero, ordinary, spike). The actual prices are read from the database at the data cut-off of the runs, so the runs must share it (`CUTOFF`). A model that is in two runs must have the same forecasts in both (within 0.01 EUR/MWh), and a run with days of the holdout is refused.

```sh
make report RUNS="/absolute/path/to/run /absolute/path/to/another/run"
```

The leaderboards of Phase 4 are [docs/backtests/phase-4-leaderboard.md](docs/backtests/phase-4-leaderboard.md) (912 days) and [docs/backtests/phase-4-leaderboard-2026.md](docs/backtests/phase-4-leaderboard-2026.md) (2026).

### Chronos-2 (a pretrained model)

`chronos` is not trained here. For each delivery day D it gets the prices of the 8064 quarter-hours (84 days) that end at the last quarter-hour before D, the `base` features without the price columns (it sees the prices itself) as past values for the same quarter-hours and as known values for D, and returns the 10%, 50% and 90% quantiles of every quarter-hour of D (sorted). The median is the forecast and the other two are its band. A day whose own covariates are missing falls back to the EPF naive forecast like every model. A missing price or covariate in the context is passed as NaN, which the model ignores (it builds its attention mask from the NaN values), and nothing is filled in.

The weights are `amazon/chronos-2` at one pinned commit (the one that added them on 2025-10-30), in float32. They are about 456 MiB and are downloaded to `EPP_DATA_DIR/huggingface` the first time `chronos` is scored, without a token and with the hub's telemetry off (this is the one request that does not go to a data source: to huggingface.co, once). After that they are read from the folder and nothing is requested. The device is `EPP_PRETRAINED_DEVICE`. The weights were published on 2025-10-30 and may have seen the prices of the days before, so only the days from 2025-11-01 are certain to be unseen: every score table has the scope "from 2025-11-01" for all models, and the report states this.

### TabPFN-2 (a pretrained model)

`tabpfn` and `tabpfn_full` are not trained here either. TabPFN reads a table of rows in one pass and predicts new rows from it, so for each delivery day D the context is the rows of the 365 days before D, one quarter-hour per hour with the offset rotating by one quarter-hour a day (8760 rows, at most 10,000, the newest). A row has the `base` features (`tabpfn_full`: the groups of `ridge_full`), the price columns included, and the slot of the quarter-hour as a number. It returns the 10%, 50% and 90% quantiles of every quarter-hour of D (sorted): the median is the forecast and the other two are its band. A row without a price is left out of the context, a missing input in the context is passed as NaN, and a day whose own inputs are missing falls back to the EPF naive forecast. Fewer than 90 complete days in the 365 before a block is an error, as for Ridge. The model is called again for every day, so it sees the newest prices every day, while the trained models are refitted every 7 days.

Only the weights of TabPFN version 2 are used: `Prior-Labs/TabPFN-v2-reg` at one pinned commit, the file `tabpfn-v2-regressor.ckpt` (about 42 MiB, published on 2025-01-05, checked against its SHA-256 on every load). The later versions are non-commercial and ask for a licence acceptance, so the loader never lets the package pick a file and fails if it would load another one. The file is downloaded to `EPP_DATA_DIR/huggingface` the first time a TabPFN model is scored, without a token, a browser login or telemetry (one request to huggingface.co, once), and read from there afterwards. The device is `EPP_PRETRAINED_DEVICE`. The model card does not state what the weights were trained on, so, as for Chronos-2, only the days from 2025-11-01 are certain to be unseen: the scope "from 2025-11-01" holds for all models.

### Averages of the pretrained models

`average` is the mean of `chronos` and `tabpfn`, and `average_full` the mean of `chronos` and `tabpfn_full`. The weights are equal and nothing is fitted or tuned. Its band is the mean of the 10% and 90% quantiles of its members (a mean of sorted quantiles stays sorted). On a day when a member fell back to the EPF naive forecast, the members that did not are used; when none is left, the forecast is the EPF naive forecast, the day counts as a fallback day of the average, and it gets the band of the EPF naive forecast. Asking for an average also runs and scores its members, and the Diebold-Mariano tests compare it with each of them.

## Daily forecast and score

Forecast one delivery day with a pretrained model or an average (`chronos`, `tabpfn`, `tabpfn_full`, `average`, `average_full`), and score it once the prices of the day are published. Both migrate the dev database first:

```sh
make forecast DAY=2025-10-27 MODEL=average_full
make score DAY=2025-10-27
```

The forecast reads only what was known at 10:00 Athens time on the day before, so a day whose issue time has not come is refused. It is the value the backtest gives for the same data: P10, P50 and P90 for every quarter-hour, stored in `forecast_run` and `forecast`. The same computation also stores the members of an average and the three baselines (`yesterday`, `last_week`, `epf_naive`), each as a run of its own with its own `fallback` flag, so that all of them are scored on live days. The website still shows only `average_full`. A rerun replaces the rows of that model and day, each model on its own, except that a live forecast, one made before the gate closure of its day (13:00 Athens on the day before, before which no price can exist), is never replaced by one that is not live, and a live forecast that is not a fallback never by a fallback. A kept run does not stop the other models from being stored, and the command fails only if the run of the asked model is the kept one. When an input is missing the backtest's rule applies, and when the model fails (for example its weights cannot be loaded) the EPF naive forecast is stored instead, marked `fallback`, next to the baselines (the members of an average are then not stored). `make score` writes the MAE, the EPF naive MAE, rMAE, pinball loss and P10-P90 coverage (percent) of every live forecast of the day to `forecast_score`: one stored before the gate closure. A later one, such as a forecast of a past day, is skipped, and if none is left the command fails.

## Scheduled jobs (Docker)

The daily run is a container of its own (`ml-python/Dockerfile`) that runs `deploy/crontab` with supercronic. It needs Docker and `deploy/.env`:

```sh
make up                            # builds, migrates, creates the jobs' database login, starts db, jobs and web
make jobs-run JOB=forecast         # run a job now: ingest, forecast, score or catch-up
make jobs-leaderboard RUNS=...     # see Website export
docker compose -f deploy/docker-compose.yml logs jobs
make down                          # the volumes stay
```

| Athens time | Command | What it does |
| --- | --- | --- |
| 09:45 | `epp daily ingest` | ingest all sources (the ADMIE files of tomorrow are out by about 09:40) |
| 10:00 | `epp daily forecast` | ingest again, forecast tomorrow with `average_full`, export |
| every 30 min, 10:15 to 23:45 | `epp daily catch-up` | the same as 10:00, only if tomorrow has no forecast yet, or before 13:00 a fallback |
| 14:30, 16:30, 20:00 | `epp daily score` | ingest, score the live forecasts whose prices are out, export |

Every step is a process of its own with a time limit (the export has 30 minutes, because its first run builds the file of every month and takes several minutes): a failed ingest does not stop the forecast, and a failed forecast does not stop the export. If the forecast step stored nothing (it was killed or ran out of memory), the EPF naive forecast is stored in a short step after it. Until 13:00 the catch-up tries a fallback again, and a fallback never replaces a live forecast that is not one. A job with a failed step exits non-zero and logs which. A forecast made after 13:00 (the machine was off or asleep) is stored as made afterwards: the site says so and it is never scored (DEC-040).

The jobs connect as the database role `epp_jobs`. It is granted `SELECT` on the tables, `INSERT` on `observation` and `INSERT`, `UPDATE` and `DELETE` on the three forecast tables; it owns nothing, and, like every Postgres role, it can still change its own password and settings. `make jobs-role` (part of `make up`) writes its password to `deploy/secrets/` (gitignored). The containers hold on to the file they started with: after replacing it, run `make down`, then `make up`. The weights, the HEnEx archives, the request counts and the logs are on the `jobs-data` volume, and the export goes to the `export-data` volume that the web server reads. The first forecast downloads the weights (about 500 MB). The image records the git commit it was built from.

The jobs run on the CPU, unless the models run elsewhere ([Where the forecast runs](#where-the-forecast-runs)). On a machine with an NVIDIA GPU and the NVIDIA container toolkit, `make up TORCH=gpu` uses the GPU instead (and `TORCH=gpu` for `jobs-run`). Measured on 2026-12-28 for one `average_full` forecast, limited to 4 CPUs on a desktop that was busy with other work: CPU 19 minutes and 1.7 GB of memory, GPU (RTX 4070 Ti) 49 seconds and 2.3 GB. Image sizes: CPU 2.6 GB, GPU 10.3 GB. A slower CPU takes longer: from 10:00 the forecast step has two hours.

## Where the forecast runs

The daily job can run the two pretrained models on another machine, which has a GPU. Everything else (the database, ingest, features, average, storing and export) stays where the jobs run. One setting in `deploy/.env` switches it (then `make up` again):

| `EPP_FORECAST_ON` | The models run |
| --- | --- |
| `local` (default) | in the jobs container |
| `desktop` | on a desktop with an NVIDIA GPU, over SSH |
| `colab` | on a Colab T4 GPU |

Several places, separated by commas, are tried in order: `colab,desktop` uses the desktop only when Colab fails. If every remote step fails, the job makes the forecast locally, and the EPF naive forecast if that fails too. Only `epp daily` reads the setting: `epp forecast` runs locally unless you pass `--on desktop` or `--on colab`. The stored run says where it ran and on which GPU.

### Colab

`colab` sends the inputs of the forecast, which include HEnEx prices, to Google. Whether the HEnEx terms allow that is not confirmed. A free GPU is not guaranteed.

```sh
make up
make colab-login      # visit the printed URL and paste the code back
make colab-logout     # removes the login
```

The login is stored unencrypted on the Docker volume `colab-login`, which holds nothing else: anyone who controls Docker on the machine can read it. Then set `EPP_FORECAST_ON=colab`.

### Desktop

The desktop runs one container: an SSH server that can only run the forecast worker. It uses the GPU only during a forecast, listens on the Tailscale address of the desktop only, and lets in one key. It works on Linux with the NVIDIA container toolkit and on Windows with Docker Desktop and WSL. The desktop must be on, with Docker running.

On the server, make a key without a passphrase:

```sh
install -d -m 700 deploy/secrets
ssh-keygen -t ed25519 -N '' -C epp-jobs -f deploy/secrets/desktop_ssh_key
chmod 644 deploy/secrets/desktop_ssh_key      # for the user of the container, inside the 0700 directory
```

On the desktop, copy `deploy/desktop/.env.example` to `deploy/desktop/.env`, fill in the public key and the Tailscale address, and start the worker from the same commit as the server:

```sh
make jobs-build TORCH=gpu
make desktop-up       # prints the fingerprint of the host key
```

If the access rules of the tailnet do not let the server reach the desktop, allow it TCP port 2222 there. Then record the host key on the server, and compare its fingerprint with the printed one:

```sh
ssh-keyscan -p 2222 -t ed25519 100.x.y.z > deploy/secrets/desktop_known_hosts
ssh-keygen -lf deploy/secrets/desktop_known_hosts
```

Then, in `deploy/.env` on the server:

```sh
EPP_FORECAST_ON=desktop
EPP_FORECAST_SSH_HOST=ssh://epp@100.x.y.z:2222
EPP_DESKTOP_SSH_KEY=./secrets/desktop_ssh_key
EPP_DESKTOP_KNOWN_HOSTS=./secrets/desktop_known_hosts
```

The address must be the one in the known-hosts file. The first forecast downloads the weights to the volume `epp-weights` on the desktop, which also keeps the host key.

## Website

`frontend/` is a static page (Vite and TypeScript) that explores the data and the models with zoomable Apache ECharts charts, drawn on canvas so that the Content-Security-Policy needs no exception. It has eight views:

- **Forecast:** the real price and the forecasts of the chosen models in one chart, over any range of days. It starts with the latest days: the forecasts that were made in advance with their P10-P90 band, the cheapest and most expensive hours and the load and renewables forecasts. Every model of the daily run can be chosen, each with its own band, time it was made and fallback note. Below are the live scores: each chosen model's average miss per day, and a ranking of all of them over the days on which all were scored. The real price reaches back to November 2020 and the backtest forecasts of the models to 2024. Up to June 2026 the model lines are backtest forecasts, which the page says are not live ones; from July 2026 only live forecasts are drawn. Days that a pretrained model may have seen in training are shaded.
- **Prices:** the price range of each day, week or month since November 2020, a heatmap of hours, the average day of each year and the days with a price at or below zero.
- **Mix:** generation by source against the load, trade with each neighbour, the average day and a heatmap of when each source runs.
- **Inputs:** one chart for each input of the models, weather per city and the availability per fuel included, all moving together.
- **Drivers:** any input against the price, with a trend line and the correlation.
- **Models:** each model's error by day since 2024, and from January to June 2026 by hour, month and kind of price, the coverage of its likely range, and the ranking with RMSE and R².
- **Plants:** the availability of each power plant by day, a heatmap per fuel.
- **API:** every JSON file of the site with its fields, units, an example address and its schema.

The views with a time axis have From and To date fields, linked with the zoom. A chart draws at most 92 days every 15 minutes: the Forecast and Mix views show daily values for a longer range, and the Inputs and Drivers views use its last 92 days. Each chart has a table of the same values and can be read with the keyboard. The page reads JSON files from `data/` next to it, described by the JSON Schemas in `schemas/`; each view loads only what it shows, month by month and model year by model year. An export without the data of the Hellenic Energy Exchange still works: each view says what is not shown. The repository has invented example files in `frontend/fixtures/`.

It needs Node (version in `frontend/.nvmrc`) and npm:

```sh
make site-setup
make site-lint site-test site-build
make site-serve                    # the web image with the example data, on http://127.0.0.1:8081
make site-serve-down
(cd frontend && npx playwright install --with-deps chromium)
make site-smoke                    # tests that web image in a browser
```

The typeface is Commissioner, self-hosted from `@fontsource-variable/commissioner` under the SIL Open Font License 1.1; its licence is served as `font-licence.txt` (a copy of the package's `LICENSE`, in `frontend/public/`).

### Web server

`make web-up` builds the image of `deploy/web/` (the built site in nginx) and starts the `web` service on http://127.0.0.1:8080 (`EPP_WEB_PORT` in `deploy/.env` changes the port); `make web-down` stops it. It runs without root, with a read-only file system, no capabilities and its own network. The security headers and the cache rules are in `deploy/web/nginx.conf`. HSTS is not set there: it belongs to whatever ends TLS, which is not set up yet.

The JSON files are read from the `export-data` volume, not from the image, and a file replaced there is served at once. The scheduled jobs write them ([Website export](#website-export)); until a file is there, the page says in its section that it is not available. A writer runs as uid 10001 and must give each file mode 0644 before it renames it into place.

## Backups

```sh
make backup          # dump the dev database (the db service must be running)
make restore-check   # restore the newest dump into a throwaway container and compare it
make restore-check FILE=path/to/epp-20261228T000000Z.dump
```

`make backup` writes `epp-<UTC time>.dump` (the custom format of `pg_dump`, compressed with zstd) and `epp-<UTC time>.manifest` with mode 0600 to `EPP_BACKUP_DIR`, or else to `backups/` in `EPP_DATA_DIR` (default `ml-python/data/backups`, which is gitignored; `git clean -x` or removing the checkout deletes it). The manifest holds the SHA-256 of the dump and, read from the same snapshot, the schema version, the rows of every table and a hash of the observations. The newest 14 backups are kept (`EPP_BACKUP_KEEP`). `make restore-check` checks the dump against its manifest; it has no access to the dev database. Nothing runs backups on a schedule yet.

A backup on the same disk does not survive a dead disk. An off-site copy is not built: it needs a destination (another machine or a storage service, with its account), encryption before the data leaves, a key kept somewhere other than this machine, and a restore check of a copy fetched from there. A dump has no roles or passwords, and its grants name the role of the scheduled jobs: to restore for real, start an empty `db` service, create the role (`CREATE ROLE epp_jobs NOLOGIN;`), run `pg_restore` into it and then `make jobs-role`.

## Website export

The website is static and reads JSON files. Write them from the database, after migrating the dev database:

```sh
make export OUTPUT=data/site
make export OUTPUT=data/site WITH_ACTUALS=1
make export OUTPUT=data/site LEADERBOARD_RUNS="ml-python/data/backtests/RUN_A ml-python/data/backtests/RUN_B"
make export OUTPUT=data/site LEADERBOARD_RUNS="ml-python/data/backtests/RUN_A" HISTORY_RUNS="ml-python/data/backtests/LONG_A"
make export OUTPUT=data/site ALL_MONTHS=1
```

`live-<name>-<year>.json` has every stored forecast of one model in the delivery days of one year: P10, P50 and P90 per quarter-hour from the first day to the last (value `i` is for the interval that starts `i` times 15 minutes after `start`, null without a forecast), and for each day the time it was made (`made_at`), the information cut-off (`issued_at`), whether it was made before the gate closure of its day (`live`) and whether a simple rule made it (`fallback`). `live-index.json` lists the models with their first and last day and years. `scores.json` has every live score of every model, and `status.json` the last time new data arrived per source, the last forecast of `average_full` and its recent fallback days. Each file is checked against its schema in `schemas/` before any file is replaced, and a failing check leaves the old files. Each file is replaced atomically, the set of files is not. An empty database gives valid files with no forecasts.

For the charts there are also:

- `market-recent.json`: the market series of the last 60 delivery days with data, every 15 minutes: price, load, volumes by fuel, border flows, forecasts, ISP system requirements, available lignite, gas and hydro capacity, and weather. Forecasts, availability and weather are as known at the issue time of their day.
- `plants.json`: the available capacity of each lignite, gas and hydro unit per delivery day, as known at the issue time of the day, with its highest value. It is ADMIE data, so it is written with and without `WITH_ACTUALS=1`, and in full every time.
- `market-daily.json`: one row per delivery day from 2020-11-01, with the open, high, low, close and mean price, the quarter-hours at or below 0, the mean load, fuels and borders, and the price of each hour. It is HEnEx data only, so it is written only with `WITH_ACTUALS=1`.
- `market-YYYY-MM.json`: the same series and layout for every delivery day of one month, from 2020-11, and `market-months.json`, the months there are. A month file is written when the month has a day of the last 7 days (or later), when it is missing, ends early or has other series, and every month with `ALL_MONTHS=1` (`--all-months`): use that after a backfill or a revision of older data.
- With `LEADERBOARD_RUNS`, one `model-<name>-<year>.json` per model and year (forecast, band and, with `WITH_ACTUALS=1`, the actual price, the run it comes from and its data cut-off), `models-index.json` (per model the first and last day, the days without a forecast, the years, and before which day a pretrained model may have seen the prices) and `model-errors.json` (MAE by hour, month and price regime, coverage by hour). Value `i` of a model file is for the interval that starts `i` times 15 minutes after its `start`.

Which runs to pass: `LEADERBOARD_RUNS` are the runs that are scored against each other, all with the same data cut-off and started on 1 January (today `--start 2026-01-01 --end 2026-07-01`). `HISTORY_RUNS` (`--history-run`) are the long runs (`--start 2024-01-01`), which only fill the model files: a year that a leaderboard run has of a model comes from it, so the file matches the scores, and the other years come from a history run. Do not pass a long run as a leaderboard run: a trained model forecasts differently in it, because the weeks of its retraining are counted from the first day of the run, and the export refuses the two. It also refuses history runs without leaderboard runs, two history runs that differ in a model or its days, and a run without the data cut-off line in its report.

Without `WITH_ACTUALS=1` the price, volume, border and HEnEx load series are not in `market-recent.json`, the `yesterday`, `last_week` and `epf_naive` model files (copies of prices) are not written, the other model files have no `actual` and null `p10`, `p50` and `p90` on their fallback days (a fallback forecast is a copy of earlier prices), and files of an earlier export that hold prices are removed from the directory.

The actual prices are left out unless `WITH_ACTUALS=1` (`epp export --with-actuals`), because the HEnEx terms prohibit republishing them. A fallback forecast and the `yesterday`, `last_week` and `epf_naive` forecasts are copies of earlier prices, so without the flag they are in no live file (their scores are in `scores.json`). With the flag, the live files have the actual prices and fallback days only for live days (the market files hold the raw prices of every day, with no forecast next to them): next to a forecast made afterwards they would be an unofficial look at the holdout, which `make score` refuses too.

`leaderboard.json` (MAE, RMSE, R2, rMAE, pinball loss and coverage per model) is written only with `LEADERBOARD_RUNS` (`epp export --leaderboard-run DIR`, repeatable), the folders of recorded `epp backtest` runs, merged as `make report` does: the common days from 2025-11-01, which the pretrained weights cannot have seen. Without it the file is left as it is, because it changes only when a backtest does.

In Docker, the scheduled jobs (above) write the files that need no backtest run to the volume of the web server after every forecast and score. `EPP_EXPORT_WITH_ACTUALS=true` in `deploy/.env` (then `make up` again) makes them write the actual prices too, under the rules above. The jobs never write `leaderboard.json` or the model files; put them on the volume once, and again after a new backtest, with the run folders mounted read-only (they must be readable by other users, and were made with the database the jobs use or one with the same prices):

```sh
make jobs-leaderboard RUNS="ml-python/data/backtests/RUN_A ml-python/data/backtests/RUN_B" HISTORY_RUNS="ml-python/data/backtests/LONG_A"
```

## Data sources

- [HEnEx](https://www.enexgroup.gr/) (Hellenic Energy Exchange): the Greek day-ahead market results, used for the day-ahead price, the traded volumes by fuel and the border flows. Data belongs to EnEx Group; see its [terms of use](https://www.enexgroup.gr/en/terms-of-use).
- [ADMIE / IPTO](https://www.admie.gr/) (Greek transmission system operator): the day-ahead load and RES forecasts, the ISP requirements (mandatory hydro, commissioning, reserves) and the unit availability per fuel and per unit, every published version (the last two only before the 13:00 gate closure).
- Weather data by [Open-Meteo.com](https://open-meteo.com/), licensed [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/): ECMWF IFS model runs as issued.

## Third-party models

- [Chronos-2](https://huggingface.co/amazon/chronos-2) by Amazon (Ansari et al., 2025), the pretrained forecasting model that `chronos` uses as it is, with the [chronos-forecasting](https://github.com/amazon-science/chronos-forecasting) package. Both the code and the weights are licensed [Apache-2.0](https://www.apache.org/licenses/LICENSE-2.0). The weights are not in this repository: each user downloads them from the Hugging Face hub (no account and no token).
- Built with PriorLabs-TabPFN: [TabPFN version 2](https://huggingface.co/Prior-Labs/TabPFN-v2-reg) by Prior Labs, the pretrained model of `tabpfn` and `tabpfn_full`, under the Prior Labs License (Apache-2.0 with an attribution clause). The weights are not in this repository either.



Each run writes a rotating JSON log to `ml-python/logs/epp.log` (path, level and rotation size come from the `EPP_LOG_*` settings) and a readable log to stderr. Secret values are masked.

## Contributing

See [AGENTS.md](AGENTS.md) for commands and rules, and [docs/decisions.md](docs/decisions.md) for why things are the way they are.
