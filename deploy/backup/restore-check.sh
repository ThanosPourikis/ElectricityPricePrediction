#!/usr/bin/env bash
# `make restore-check` (DEC-046): restore the newest backup, or FILE=, into a throwaway Postgres and
# compare it with the facts recorded at backup time.
#
# It cannot touch the db service or its volume: it never calls Compose, mounts nothing (the dump
# goes in on stdin), and its container has no network. It removes only the container it named
# itself, with that container's own anonymous volume.
# shellcheck source-path=SCRIPTDIR source=common.sh
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"

file=${FILE-}
if [[ -z $file ]]; then
    file=$(manifests "$(backup_dir)" | tail -n 1)
    [[ -n $file ]] || die "no backup in $(backup_dir)"
fi
base=${file%.dump}
base=${base%.manifest}
dump=$base.dump
manifest=$base.manifest
[[ -f $dump ]] || die "no dump $dump"
[[ -f $manifest ]] || die "no manifest $manifest"
for key in sha256 schema_version rows content_sha256; do
    grep -q "^$key " "$manifest" || die "$manifest records no $key"
done

recorded=$(awk '$1 == "sha256" { print $2 }' "$manifest")
actual=$(sha256sum <"$dump")
[[ ${actual%% *} == "$recorded" ]] || die "checksum mismatch: $dump is not the file that was written"

# The pinned image of the db service, so that pg_restore matches pg_dump.
image=$(awk '$1 == "image:" && $2 ~ /^postgres:/ { print $2 }' "$deploy/docker-compose.yml")
[[ -n $image ]] || die "no postgres image in the compose file"
name=epp-restore-check-$$-$RANDOM
trap 'docker rm --force --volumes "$name" >/dev/null 2>&1 || true' EXIT
# Trust authentication is safe here: nothing can connect from outside the container.
docker run --detach --name "$name" --init --network none --memory 2g --cpus 2 \
    --env POSTGRES_USER=epp --env POSTGRES_DB=epp --env POSTGRES_HOST_AUTH_METHOD=trust \
    "$image" >/dev/null
# TCP only answers once the real server is up, not the one that initialises the data.
for ((i = 0; ; i++)); do
    docker exec "$name" pg_isready -q -h 127.0.0.1 -U epp -d epp && break
    ((i < 120)) || die "postgres did not become ready"
    sleep 0.5
done

docker exec -i "$name" pg_restore --exit-on-error --no-privileges -U epp -d epp <"$dump" || die "pg_restore failed on $dump"

expected=$(grep -v '^sha256 ' "$manifest")
restored=$(facts "$name")
if [[ $restored != "$expected" ]]; then
    diff <(echo "$expected") <(echo "$restored") >&2 || true
    die "the restored database differs from the record (< recorded, > restored)"
fi
echo "$restored"
echo "restore check passed: $dump matches its record"
