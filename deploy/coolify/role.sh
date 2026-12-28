#!/usr/bin/env bash
# The role step of docker-compose.yaml in this folder: write EPP_JOBS_PASSWORD to the volume that
# the jobs read, and give their database role its login and that password (set-jobs-password.sh).
# Runs on every deployment. The passwords come in variables and are on no command line.
set -euo pipefail

file=/secret/jobs_db_password
# Readable for the user of the jobs. Only the jobs and this step mount the volume.
umask 022
printf '%s' "${EPP_JOBS_PASSWORD:?}" >"$file"
export PGHOST=db PGPASSWORD="${POSTGRES_PASSWORD:?}"
# `env` runs psql here, with the variables above.
exec set-jobs-password.sh "$file" env
