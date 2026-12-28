#!/usr/bin/env bash
# `make backup` (DEC-046): a compressed dump of the database of the db service, with the pg_dump of
# its own image, and a manifest of facts read from the same snapshot. Only reads the database.
# EPP_BACKUP_KEEP (14) backups are kept. EPP_BACKUP_CONTAINER names another container (tests).
# shellcheck source-path=SCRIPTDIR source=common.sh
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
umask 077

keep=${EPP_BACKUP_KEEP:-14}
[[ $keep =~ ^[1-9][0-9]*$ ]] || die "EPP_BACKUP_KEEP must be a positive number, not $keep"
# Compose reads the whole file, which wants a password that this command does not use.
container=${EPP_BACKUP_CONTAINER:-$(POSTGRES_PASSWORD=unused docker compose -f "$deploy/docker-compose.yml" ps -q db)}
[[ -n $container ]] || die "the db service is not running: start it with make migrate"

dir=$(backup_dir)
mkdir -p "$dir"
name=epp-$(date -u +%Y%m%dT%H%M%SZ)
dump=$dir/$name.dump
manifest=$dir/$name.manifest
[[ ! -e $dump && ! -e $manifest ]] || die "$name exists already"
# A failed or interrupted run leaves no file under a backup's name.
trap 'rm -f -- "$dir/.$name.dump.partial" "$dir/.$name.manifest.partial"' EXIT

# One session holds a transaction open, so that the dump and the facts see the same data while
# the database is being written to.
coproc holder { docker exec -i "$container" psql -X -q -A -t -v ON_ERROR_STOP=1 -U epp -d epp; }
# shellcheck disable=SC2154 # set by coproc
holder_pid=$holder_PID
printf '%s\n' "BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;" "SELECT pg_export_snapshot();" >&"${holder[1]}"
read -r -t 60 snapshot <&"${holder[0]}" || die "the database gave no snapshot"

docker exec "$container" pg_dump -U epp -d epp --format=custom --compress=zstd \
    --snapshot="$snapshot" >"$dir/.$name.dump.partial"
{
    sum=$(sha256sum <"$dir/.$name.dump.partial")
    echo "sha256 ${sum%% *}"
    facts "$container" "$snapshot"
} >"$dir/.$name.manifest.partial"

input=${holder[1]}
exec {input}>&-
wait "$holder_pid"

# The manifest comes last: a backup without one is not a backup.
mv -- "$dir/.$name.dump.partial" "$dump"
mv -- "$dir/.$name.manifest.partial" "$manifest"
echo "$dump ($(stat -c %s "$dump") bytes)"

mapfile -t all < <(manifests "$dir")
for ((i = 0; i < ${#all[@]} - keep; i++)); do
    rm -f -- "${all[i]}" "${all[i]%.manifest}.dump"
    echo "removed the old backup ${all[i]%.manifest}"
done
