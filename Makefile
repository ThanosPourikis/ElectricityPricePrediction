# Run `make` with no target to list the recipes. Recipes run from the repo root.
.DEFAULT_GOAL := help
UV := uv --directory ml-python

.PHONY: help setup lint fmt test audit lint-workflows verify

help: ## List the recipes
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*## "}; {printf "  %-16s %s\n", $$1, $$2}'

setup: ## Install locked dependencies and the git hooks
	$(UV) sync --locked
	uvx pre-commit install

lint: ## Lint, format check and type check
	$(UV) run ruff check .
	$(UV) run ruff format --check .
	$(UV) run mypy

fmt: ## Apply formatting and autofixes
	$(UV) run ruff format .
	$(UV) run ruff check --fix .

test: ## Run the unit tests with a coverage report
	$(UV) run pytest

audit: ## Audit the locked dependencies for known vulnerabilities (uv audit is a preview feature)
	$(UV) audit --locked --preview-features audit-command

lint-workflows: ## Lint the GitHub Actions workflows (actionlint) and audit them (zizmor)
	uvx --from actionlint-py@1.7.12.25 actionlint
	uvx zizmor@1.33.1 --no-progress .github/workflows

verify: lint test audit lint-workflows ## Everything CI runs. Run before every push
