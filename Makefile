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
# The website. npm comes with Node (version in frontend/.nvmrc).
NPM ?= npm
SITE := $(NPM) --prefix frontend

ifeq ($(filter $(TORCH),cpu gpu),)
$(error TORCH must be cpu or gpu, not "$(TORCH)")
endif

.PHONY: help setup lint fmt test test-integration test-live audit lint-workflows verify migrate ingest backtest site-setup site-lint site-test site-build \
	site-smoke site-audit

help: ## List the recipes
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*## "}; {printf "  %-16s %s\n", $$1, $$2}'

setup: ## Install locked dependencies (TORCH=cpu or gpu, default cpu) and the git hooks
	$(UV) sync --locked $(GROUPS)
	uvx pre-commit install

lint: ## Lint, format check and type check
	$(RUN) ruff check .
	$(RUN) ruff format --check .
	$(RUN) ty check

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

lint-workflows: ## Lint the GitHub Actions workflows (actionlint) and audit them (zizmor)
	uvx --from actionlint-py@1.7.12.25 actionlint
	uvx zizmor@1.33.1 --no-progress .github/workflows

# The site targets are not part of verify, so it runs without Node. CI runs them in the site job.
verify: lint test test-integration audit lint-workflows ## Everything CI runs but the site. Run before every push

site-setup: ## Install the locked dependencies of the website (needs Node and npm)
	$(SITE) ci

site-lint: ## Lint and type check the website
	$(SITE) run lint

site-test: ## Run the website's unit and schema tests
	$(SITE) test

site-build: ## Build the website into frontend/dist
	$(SITE) run build

site-smoke: ## Test the built website in a browser (needs site-build and Playwright's Chromium)
	$(SITE) run smoke

site-audit: ## Audit the website's dependencies for known vulnerabilities
	$(SITE) audit

migrate: ## Start the dev database and apply the migrations (needs deploy/.env)
	$(COMPOSE) run --rm migrate

ingest: ## Ingest data: make ingest SOURCE=all|henex|admie|openmeteo START=YYYY-MM-DD END=YYYY-MM-DD
	@test -n "$(START)" || { echo "START is required, e.g. START=2025-10-25"; exit 1; }
	@test -n "$(END)" || { echo "END is required, e.g. END=2025-10-27"; exit 1; }
	@$(MAKE) --no-print-directory migrate
	$(RUN) epp ingest --source $(SOURCE) --start $(START) --end $(END)

backtest: START ?= 2024-01-01
backtest: END ?= 2026-07-01
backtest: ## Score the baselines and MODELS (Ridge, LEAR, tree, DDNN, Chronos-2, TabPFN-2 and average names) on [START, END): make backtest START=YYYY-MM-DD END=YYYY-MM-DD MODELS="ridge ridge_full" CUTOFF=2026-12-15T17:00:00+02:00
	$(RUN) epp backtest --start $(START) --end $(END) $(if $(MODELS),--models $(MODELS)) $(if $(CUTOFF),--data-cutoff $(CUTOFF))
