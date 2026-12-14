set windows-shell := ["powershell.exe", "-NoLogo", "-NoProfile", "-Command"]

default:
    @just --list

# Install locked dependencies and the git hooks.
setup:
    uv --directory ml-python sync --locked
    uvx pre-commit install

# Lint, format check and type check.
lint:
    uv --directory ml-python run ruff check .
    uv --directory ml-python run ruff format --check .
    uv --directory ml-python run mypy

# Apply formatting and autofixes.
fmt:
    uv --directory ml-python run ruff format .
    uv --directory ml-python run ruff check --fix .

# Run the unit tests with a coverage report.
test:
    uv --directory ml-python run pytest

# Audit the locked dependencies for known vulnerabilities (uv audit is still a preview feature).
audit:
    uv --directory ml-python audit --locked --preview-features audit-command

# Lint the GitHub Actions workflows (actionlint) and audit them for security problems (zizmor).
lint-workflows:
    uvx --from actionlint-py@1.7.12.25 actionlint
    uvx zizmor@1.33.1 --no-progress .github/workflows

# Everything CI runs. Run before every push.
verify: lint test audit lint-workflows
