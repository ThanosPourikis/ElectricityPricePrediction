# shellcheck shell=bash
# Shared by backup.sh and restore-check.sh.
set -euo pipefail
shopt -s inherit_errexit

deploy=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
# The exact names of backup.sh: nothing else is ever picked up or deleted.
MANIFEST_NAME='^epp-[0-9]{8}T[0-9]{6}Z\.manifest$'

die() {
    echo "error: $*" >&2
    exit 1
}

# EPP_BACKUP_DIR, or backups/ in EPP_DATA_DIR (relative to ml-python/, as for the CLI).
backup_dir() {
    local data=${EPP_DATA_DIR:-data}
    [[ $data == /* ]] || data=${deploy%/deploy}/ml-python/$data
    echo "${EPP_BACKUP_DIR:-$data/backups}"
}

# The manifests in directory $1, oldest first: the names carry the UTC time.
manifests() {
    local file
    for file in "$1"/*.manifest; do
        if [[ -e $file && ${file##*/} =~ $MANIFEST_NAME ]]; then echo "$file"; fi
    done
}

# psql in container $1 with the SQL on stdin. Connections inside the container need no password.
query() {
    docker exec -i "$1" psql -X -q -A -t -v ON_ERROR_STOP=1 -U epp -d epp
}

# What a restore must give back, read from container $1 (at the exported snapshot $2, if given):
# the schema version, the rows of every table and a hash of all observations.
facts() {
    local begin="BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;" hash
    if [[ -n ${2-} ]]; then begin+=" SET TRANSACTION SNAPSHOT '$2';"; fi
    query "$1" <<SQL
$begin
SELECT 'schema_version ' || max(version) FROM schema_migrations;
SELECT format('SELECT %L || count(*) FROM %I.%I', format('rows %s.%s ', schemaname, tablename),
    schemaname, tablename)
FROM pg_tables WHERE schemaname NOT IN ('pg_catalog', 'information_schema')
ORDER BY schemaname, tablename \gexec
SQL
    hash=$(query "$1" <<SQL | sha256sum
$begin
SET TimeZone = 'UTC';
SET datestyle = 'ISO';
COPY (SELECT * FROM observation ORDER BY series_id, ts_utc, available_at) TO STDOUT;
SQL
    )
    echo "content_sha256 observation ${hash%% *}"
}
