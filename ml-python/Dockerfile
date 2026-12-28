# The image of the scheduled jobs (DEC-051). Built from the repo root:
# make jobs-build (TORCH=cpu or gpu). It is never pushed to a registry.
ARG TORCH=cpu

FROM ghcr.io/astral-sh/uv:0.13.15@sha256:9e1afff0fa28872489c48436636abdb8b81f1a7cb4ad2052e73cb28b834f0027 AS uv

# The scheduler, and a check of the crontab. `make lint-image` builds only this stage.
FROM python:3.15-slim-trixie@sha256:0f67aa500f18586fe4e9bb124c4431661e28e5254fddab76027fc8b8fc751b8a AS schedule
# supercronic publishes only SHA-1 sums: this SHA-256 is of the release file, recorded by us.
ADD --checksum=sha256:e618162b8c48b42027460defcfebf68349011c99c65e263a9965623a035be48f --chmod=755 \
    https://github.com/aptible/supercronic/releases/download/v0.2.52/supercronic-linux-amd64 \
    /usr/local/bin/supercronic
COPY deploy/crontab /app/crontab
RUN supercronic -test /app/crontab

FROM python:3.15-slim-trixie@sha256:0f67aa500f18586fe4e9bb124c4431661e28e5254fddab76027fc8b8fc751b8a AS build
ARG TORCH
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never UV_PROJECT_ENVIRONMENT=/app/.venv
COPY --from=uv /uv /usr/local/bin/uv
# The layout of the repository, and an editable install: the code finds uv.lock and schemas/ where
# it finds them in a checkout. The root file system is read-only, so compile now.
WORKDIR /app/ml-python
COPY ml-python/pyproject.toml ml-python/uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-default-groups --group "deep-${TORCH}" --no-install-project
COPY ml-python/src ./src
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-default-groups --group "deep-${TORCH}" \
    && /app/.venv/bin/python -m compileall -q src

# The Colab CLI, for EPP_FORECAST_ON=colab: a venv of its own with none of our packages.
FROM python:3.15-slim-trixie@sha256:0f67aa500f18586fe4e9bb124c4431661e28e5254fddab76027fc8b8fc751b8a AS colab
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never UV_PROJECT_ENVIRONMENT=/opt/colab
COPY --from=uv /uv /usr/local/bin/uv
WORKDIR /tmp/colab
COPY deploy/colab/pyproject.toml deploy/colab/uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked

FROM python:3.15-slim-trixie@sha256:0f67aa500f18586fe4e9bb124c4431661e28e5254fddab76027fc8b8fc751b8a
# libgomp1 for LightGBM and XGBoost. /var/lib/epp takes the data volume and /srv/data the export
# volume: an empty volume copies this owner. openssh-client is for EPP_FORECAST_ON=desktop, and ssh
# needs the user in /etc/passwd. /var/lib/colab-login takes the volume of the Colab login. The pip of
# the base image is not used (uv installed the packages) and carries its own libraries, so it is
# removed.
RUN apt-get update \
    && apt-get install --yes --no-install-recommends libgomp1 openssh-client tzdata \
    && rm -rf /var/lib/apt/lists/* \
    && rm -rf /usr/local/lib/python*/site-packages/pip* /usr/local/bin/pip* \
    && groupadd --gid 10001 epp \
    && useradd --uid 10001 --gid 10001 --no-create-home --home-dir /tmp epp \
    && install -d -o 10001 -g 10001 -m 755 /var/lib/epp /srv/data \
    && install -d -o 10001 -g 10001 -m 700 /var/lib/colab-login
COPY --from=colab /opt/colab /opt/colab
COPY --chmod=755 deploy/colab/colab.sh /usr/local/bin/colab
COPY --chmod=644 deploy/ssh.conf /etc/ssh/ssh_config.d/epp.conf
COPY --from=schedule /usr/local/bin/supercronic /usr/local/bin/supercronic
# Owned by root: the user of the jobs can only read them.
COPY --from=build /app /app
COPY schemas /app/schemas
COPY --from=schedule /app/crontab /app/crontab
# The commit of the code, which every stored forecast records. The build fails without it. The
# make targets pass GIT_SHA; Coolify passes SOURCE_COMMIT (deploy/coolify/).
ARG SOURCE_COMMIT
ARG GIT_SHA=${SOURCE_COMMIT}
ARG GIT_DIRTY
RUN test -n "${GIT_SHA}" && test -n "${GIT_DIRTY}"
ENV PATH="/app/.venv/bin:${PATH}" \
    HOME=/tmp \
    EPP_DATA_DIR=/var/lib/epp \
    EPP_LOG_DIR=/var/lib/epp/logs \
    EPP_EXPORT_DIR=/srv/data \
    EPP_GIT_SHA="${GIT_SHA}" \
    EPP_GIT_DIRTY="${GIT_DIRTY}" \
    HF_HUB_DISABLE_TELEMETRY=1 \
    TABPFN_DISABLE_TELEMETRY=1 \
    DO_NOT_TRACK=1
# No .env is read here: the settings look for one in the working directory.
WORKDIR /app
USER 10001:10001
CMD ["supercronic", "-passthrough-logs", "/app/crontab"]
