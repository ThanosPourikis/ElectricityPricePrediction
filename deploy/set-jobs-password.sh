#!/usr/bin/env bash
# Give the database role of the scheduled jobs its login and the password in FILE (DEC-052):
# set-jobs-password.sh FILE RUNNER...
# RUNNER runs a command in the db container with stdin, e.g. `docker compose exec -T db`.
set -euo pipefail

file=$1
shift
password=$(<"$file")
psql=("$@" psql -X -q -v ON_ERROR_STOP=1 -U epp -d epp)

# \password reads the password from stdin and sends only its SCRAM hash, so the password is on no
# command line and not in the server's log, also when the statement fails.
printf '%s\n%s\n' "$password" "$password" | "${psql[@]}" -c '\password epp_jobs'
"${psql[@]}" -c 'ALTER ROLE epp_jobs LOGIN'
