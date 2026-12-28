# Run `make` with no target to list the recipes. Recipes run from the repo root.
.DEFAULT_GOAL := help
UV := uv --directory ml-python
# The torch build of the DDNN: cpu (CI and machines without an NVIDIA GPU) or gpu (CUDA). Every
# recipe syncs to the same groups, so none swaps one build for the other. Use a GPU with
# `make setup TORCH=gpu`, and set TORCH=gpu in your shell (export TORCH=gpu) for the later recipes.
TORCH ?= cpu
GROUPS := --no-default-groups --group dev --group deep-$(TORCH)
RUN := $(UV) run $(GROUPS)
COMPOSE := docker compose -f deploy/docker-compose.yml --env-file deploy/.env
SOURCE ?= all
# The scheduled jobs. TORCH=gpu runs them on an NVIDIA GPU (the override file).
STACK := $(COMPOSE) $(if $(filter gpu,$(TORCH)),-f deploy/docker-compose.gpu.yml)
# The image records the commit it was built from.
GIT_ENV = EPP_GIT_SHA=$$(git rev-parse HEAD) \
	EPP_GIT_DIRTY=$$(test -n "$$(git status --porcelain)" && echo true || echo false)
JOBS_PASSWORD := deploy/secrets/jobs_db_password
# The website. npm comes with Node (version in frontend/.nvmrc).
NPM ?= npm
SITE := $(NPM) --prefix frontend
# The web server alone needs no database password, but Compose reads the whole file.
COMPOSE_WEB := POSTGRES_PASSWORD=unused docker compose -f deploy/docker-compose.yml
# The smoke test runs its own copy of the web service, on the fixtures and its own port.
SMOKE_PORT ?= 8081
COMPOSE_SMOKE := EPP_WEB_PORT=$(SMOKE_PORT) EPP_WEB_DATA=../frontend/.smoke-data $(COMPOSE_WEB) -p epp-smoke

ifeq ($(filter $(TORCH),cpu gpu),)
$(error TORCH must be cpu or gpu, not "$(TORCH)")
endif

.PHONY: help setup lint fmt test test-integration test-live audit lint-workflows verify migrate ingest backtest report forecast score export site-setup site-lint site-test site-build \
	site-smoke site-audit site-serve site-serve-down web-up web-down \
	backup restore-check \
	jobs-build jobs-role jobs-run jobs-leaderboard desktop-up colab-login colab-logout up down lint-image

help: ## List the recipes
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*## "}; {printf "  %-16s %s\n", $$1, $$2}'

setup: ## Install locked dependencies (TORCH=cpu or gpu, default cpu) and the git hooks
	$(UV) sync --locked $(GROUPS)
	uvx pre-commit install

lint: ## Lint, format check and type check (and shellcheck for the scripts)
	$(RUN) ruff check .
	$(RUN) ruff format --check .
	$(RUN) ty check
	uvx --from shellcheck-py@0.12.0.1 shellcheck -x deploy/*.sh deploy/backup/*.sh deploy/colab/*.sh deploy/coolify/*.sh deploy/desktop/*.sh

fmt: ## Apply formatting and autofixes
	$(RUN) ruff format .
	$(RUN) ruff check --fix .

test: ## Run the unit tests with a coverage report
	$(RUN) pytest

test-integration: ## Run the integration tests (needs Docker: Postgres and dbmate containers)
	$(RUN) pytest -m integration

test-live: ## Run the live tests against the real APIs (needs Docker and the network)
	$(RUN) pytest -m live

# Advisories without a fixed release, in parts of the packages that this repo does not use. Each one
# fails the audit again as soon as a fix is released: upgrade then, and remove its line.
# GHSA-fhjh-xqqj-cjf5: lightgbm, SHAP prediction with a crafted text model file
# GHSA-rr9w-vmjp-9cg9: pillow (through tabpfn and matplotlib), ImageMath division
AUDIT_IGNORE := --ignore-until-fixed GHSA-fhjh-xqqj-cjf5 \
	--ignore-until-fixed GHSA-rr9w-vmjp-9cg9

audit: ## Audit the locked dependencies for known vulnerabilities (uv audit is a preview feature)
	$(UV) audit --locked --preview-features audit-command $(AUDIT_IGNORE)
	uv --directory deploy/colab audit --locked --preview-features audit-command

lint-workflows: ## Lint the GitHub Actions workflows (actionlint) and audit them (zizmor)
	uvx --from actionlint-py@1.7.12.25 actionlint
	uvx zizmor@1.33.1 --no-progress .github/workflows

lint-image: ## Check the jobs Dockerfile and the crontab without building the image (needs Docker)
	docker build --check -f ml-python/Dockerfile .
	docker build --target schedule --output type=cacheonly -f ml-python/Dockerfile .

# The site targets are not part of verify, so it runs without Node. CI runs them in the site job.
verify: lint test test-integration audit lint-workflows lint-image ## Everything CI runs but the site. Run before every push

site-setup: ## Install the locked dependencies of the website (needs Node and npm)
	$(SITE) ci

site-lint: ## Lint and type check the website
	$(SITE) run lint

site-test: ## Run the website's unit and schema tests
	$(SITE) test

site-build: ## Build the website into frontend/dist
	$(SITE) run build

site-serve: ## Serve the site with the example data: the web image on 127.0.0.1:SMOKE_PORT (needs Docker)
	rm -rf frontend/.smoke-data
	cp -r frontend/fixtures frontend/.smoke-data
	chmod -R a+rX frontend/.smoke-data
	$(COMPOSE_SMOKE) up --build --wait web

site-serve-down: ## Stop what site-serve started
	$(COMPOSE_SMOKE) down --volumes

site-smoke: site-serve ## Test the web image in a browser (needs Docker, site-setup and Playwright's Chromium)
	SITE_URL=http://127.0.0.1:$(SMOKE_PORT) $(SITE) run smoke; status=$$?; \
		$(MAKE) --no-print-directory site-serve-down; exit $$status

web-up: ## Build and start the web server on 127.0.0.1:8080 (EPP_WEB_PORT), serving the export volume
	$(COMPOSE_WEB) up --build --wait web

web-down: ## Stop the web server (the database keeps running)
	$(COMPOSE_WEB) rm --stop --force web

site-audit: ## Audit the website's dependencies for known vulnerabilities
	$(SITE) audit

backup: ## Dump the dev database to EPP_DATA_DIR/backups (or EPP_BACKUP_DIR), keeping EPP_BACKUP_KEEP (14)
	deploy/backup/backup.sh

restore-check: ## Restore the newest backup (or FILE=) into a throwaway container and compare it
	FILE='$(FILE)' deploy/backup/restore-check.sh

jobs-build: ## Build the image of the scheduled jobs (TORCH=cpu or gpu)
	$(GIT_ENV) $(STACK) build jobs

jobs-role: ## Migrate, then give the jobs' database role its login and the password in deploy/secrets
	@$(MAKE) --no-print-directory migrate
	@# The directory keeps other users out. The file is readable, for the user of the container.
	@install -d -m 700 deploy/secrets
	@test -s $(JOBS_PASSWORD) || head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n' > $(JOBS_PASSWORD)
	@chmod 644 $(JOBS_PASSWORD)
	@deploy/set-jobs-password.sh $(JOBS_PASSWORD) $(COMPOSE) exec -T db

up: jobs-build ## Start the database, the scheduled jobs and the web server (needs deploy/.env)
	@$(MAKE) --no-print-directory jobs-role
	$(GIT_ENV) $(STACK) up --build --wait db jobs web

down: ## Stop everything `make up` started (the volumes stay)
	$(STACK) down

jobs-run: ## Run a daily job now: make jobs-run JOB=ingest|forecast|score|catch-up (after `make up`)
	@test -n "$(JOB)" || { echo "JOB is required: ingest, forecast, score or catch-up"; exit 1; }
	$(STACK) run --rm jobs epp daily $(JOB)

jobs-leaderboard: ## Add the backtest files to the site's volume: make jobs-leaderboard RUNS="DIR ..." [HISTORY_RUNS="DIR ..."] (after `make up`)
	@test -n "$(RUNS)" || { echo "RUNS is required: the folders of backtest runs"; exit 1; }
	$(STACK) run --rm $(foreach run,$(RUNS) $(HISTORY_RUNS),-v "$(abspath $(run)):/runs/$(notdir $(run)):ro") jobs \
		epp export --output /srv/data $(foreach run,$(RUNS),--leaderboard-run /runs/$(notdir $(run))) $(foreach run,$(HISTORY_RUNS),--history-run /runs/$(notdir $(run)))

desktop-up: ## On the desktop: build and start the forecast worker (after `make jobs-build TORCH=gpu`)
	docker compose -f deploy/desktop/docker-compose.yml up -d --build
	@sleep 3; docker compose -f deploy/desktop/docker-compose.yml logs worker | grep SHA256 | tail -1

colab-login: ## Sign the jobs in to Google for EPP_FORECAST_ON=colab, interactively (after `make up`)
	$(STACK) run --rm --no-deps jobs colab sessions

colab-logout: ## Remove the Google login of the jobs
	$(STACK) run --rm --no-deps jobs colab logout

migrate: ## Start the dev database and apply the migrations (needs deploy/.env)
	$(COMPOSE) run --rm migrate

ingest: ## Ingest data: make ingest SOURCE=all|henex|admie|openmeteo START=YYYY-MM-DD END=YYYY-MM-DD
	@test -n "$(START)" || { echo "START is required, e.g. START=2025-10-25"; exit 1; }
	@test -n "$(END)" || { echo "END is required, e.g. END=2025-10-27"; exit 1; }
	@$(MAKE) --no-print-directory migrate
	$(RUN) epp ingest --source $(SOURCE) --start $(START) --end $(END)

forecast: ## Forecast a delivery day: make forecast DAY=YYYY-MM-DD MODEL=chronos|tabpfn|tabpfn_full|average|average_full
	@test -n "$(DAY)" || { echo "DAY is required, e.g. DAY=2025-10-25"; exit 1; }
	@test -n "$(MODEL)" || { echo "MODEL is required, e.g. MODEL=average_full"; exit 1; }
	@$(MAKE) --no-print-directory migrate
	$(RUN) epp forecast --day $(DAY) --model $(MODEL)

score: ## Score the forecasts of a delivery day: make score DAY=YYYY-MM-DD
	@test -n "$(DAY)" || { echo "DAY is required, e.g. DAY=2025-10-25"; exit 1; }
	@$(MAKE) --no-print-directory migrate
	$(RUN) epp score --day $(DAY)

export: ## Write the website JSON: make export OUTPUT=DIR [WITH_ACTUALS=1] [LEADERBOARD_RUNS="DIR ..."] [HISTORY_RUNS="DIR ..."] [ALL_MONTHS=1]
	@test -n "$(OUTPUT)" || { echo "OUTPUT is required, e.g. OUTPUT=data/site"; exit 1; }
	@$(MAKE) --no-print-directory migrate
	$(RUN) epp export --output "$(abspath $(OUTPUT))" $(if $(filter 1,$(WITH_ACTUALS)),--with-actuals) $(foreach run,$(LEADERBOARD_RUNS),--leaderboard-run "$(abspath $(run))") $(foreach run,$(HISTORY_RUNS),--history-run "$(abspath $(run))") $(if $(filter 1,$(ALL_MONTHS)),--all-months)

backtest: START ?= 2024-01-01
backtest: END ?= 2026-07-01
backtest: ## Score the baselines and MODELS (Ridge, LEAR, tree, DDNN, Chronos-2, TabPFN-2 and average names) on [START, END): make backtest START=YYYY-MM-DD END=YYYY-MM-DD MODELS="ridge ridge_full" CUTOFF=2026-12-15T17:00:00+02:00
	$(RUN) epp backtest --start $(START) --end $(END) $(if $(MODELS),--models $(MODELS)) $(if $(CUTOFF),--data-cutoff $(CUTOFF))

report: ## Rank the models of recorded backtest runs: make report RUNS="/path/to/run /path/to/other"
	@test -n "$(RUNS)" || { echo "RUNS is required: the folders of backtest runs, as absolute paths"; exit 1; }
	$(RUN) epp report $(RUNS)
