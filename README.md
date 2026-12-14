# Electricity Price Prediction

Day-ahead electricity price forecasting for Greece. The project is being rewritten phase by phase: a Python ML core first, then a Go API and a frontend. Progress and decisions are tracked in [docs/PLAN.md](docs/PLAN.md).

The original 2021 thesis code and results are at tag [`1.0.0`](https://github.com/ThanosPourikis/ElectricityPricePrediction/tree/1.0.0).

## Quickstart

Develop inside WSL (Ubuntu) or on Linux or macOS. Prerequisites: `make` and [uv](https://docs.astral.sh/uv/). Run `make` to list the recipes.

```sh
make setup
make verify
uv --directory ml-python run epp info
```

## Configuration

Settings are read from `EPP_*` environment variables or from `ml-python/.env`. Copy the example and edit it:

```sh
cp ml-python/.env.example ml-python/.env
```

The `.env` file is read from the working directory, so the commands above (which run in `ml-python/`) pick it up. It is gitignored.

## Logs

Each run writes a rotating JSON log to `ml-python/logs/epp.log` (path, level and rotation size come from the `EPP_LOG_*` settings) and a readable log to stderr. Secret values are masked.

## Contributing

See [AGENTS.md](AGENTS.md) for commands and rules, and [docs/decisions.md](docs/decisions.md) for why things are the way they are.
