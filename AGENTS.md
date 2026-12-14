# AGENTS.md

Electricity Price Prediction: forecasting the Greek day-ahead electricity price. The repo is a rewrite of a 2021 thesis, built phase by phase. Python owns all ML (`ml-python/`, package `epp`). The plan, decisions and phases are in [docs/PLAN.md](docs/PLAN.md), which is the source of truth: update it in the same PR as any change of direction.

## Layout (today)

```
ml-python/   uv project, package epp in src/epp/ (config, logging, cli), tests in tests/
docs/        PLAN.md (plan), decisions.md (decision log), archive/ (notes from the thesis)
Makefile     task runner (`make` lists the recipes)
```

The target layout (Go API, frontend, deploy, db) is in docs/PLAN.md. Directories are added in the phase that first needs them.

## Commands

Develop inside WSL (Ubuntu) with the checkout on the Linux filesystem, not under `/mnt/c`. Run from the repo root. Needs `make` and `uv`.

- `make setup`: install locked dependencies and the pre-commit hooks
- `make lint`: ruff check, ruff format --check, mypy
- `make fmt`: apply formatting and autofixes
- `make test`: pytest with coverage
- `make audit`: `uv audit` on the locked dependencies (fails on any known vulnerability)
- `make lint-workflows`: actionlint and zizmor on `.github/workflows`
- `make verify`: everything CI runs (lint, test, audit, lint-workflows). Run it before every push.
- `uv --directory ml-python run epp info`: run the CLI

Settings come from `EPP_*` environment variables or `ml-python/.env` (copy `ml-python/.env.example`). The `.env` file is read from the working directory, and the commands above run in `ml-python/`.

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
