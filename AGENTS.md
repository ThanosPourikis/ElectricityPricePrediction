# AGENTS.md

Electricity Price Prediction: forecasting the Greek day-ahead electricity price. The repo is a rewrite of a 2021 thesis, built phase by phase. Python owns all ML (`ml-python/`, package `epp`). The plan, decisions and phases are in [docs/PLAN.md](docs/PLAN.md), which is the source of truth: update it in the same PR as any change of direction.

## Layout (today)

```
ml-python/   uv project, package epp in src/epp/ (config, logging, cli), tests in tests/
docs/        PLAN.md (plan), archive/ (notes from the thesis)
justfile     task runner
```

The target layout (Go API, frontend, deploy, db) is in docs/PLAN.md. Directories are added in the phase that first needs them.

## Commands

Run from the repo root. Needs `uv` and `just`.

- `just setup`: install locked dependencies and the pre-commit hooks
- `just lint`: ruff check, ruff format --check, mypy
- `just fmt`: apply formatting and autofixes
- `just test`: pytest with coverage
- `just audit`: `uv audit` on the locked dependencies (fails on any known vulnerability)
- `uv --directory ml-python run epp info`: run the CLI

Settings come from `EPP_*` environment variables or `ml-python/.env` (copy `ml-python/.env.example`). The `.env` file is read from the working directory, and the commands above run in `ml-python/`.

## Rules

- uv only: no pip, no `requirements*.txt`. Commit `uv.lock`.
- Python: mypy strict, ruff clean, pydantic-settings for config, `pathlib`, `zoneinfo`, timezone-aware datetimes only.
- No `print`. Log through `epp.logging` (configured once at the entry point). No bare `except` and no swallowed exceptions.
- No data leakage: features use only data available at issue time, and every row carries `available_at`. Fit scalers and transforms inside the training fold only.
- Never commit data, models, logs or secrets. `.env` is gitignored; only `.env.example` is committed. Secret settings are `SecretStr`.
- Test fixtures live under `ml-python/tests/fixtures/` and stay small.
- Add only the dependencies, directories and `just` targets the current phase uses (YAGNI).
- Conventional Commits. One PR per phase, squash merge. No AI attribution in commits or PRs.
- No em dashes in any written text.
