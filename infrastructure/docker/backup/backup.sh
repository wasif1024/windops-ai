#!/bin/sh
# Back up every service's database and every Qdrant collection (DAT-003, ADR 0055).
#
# Writes /backups/<UTC time>/ with:
#   postgres/globals.sql    the logins, with their password hashes
#   postgres/<db>.dump      each windops_ database, in pg_dump's custom format
#   qdrant/<name>.snapshot  each collection, as Qdrant's own snapshot
#   SHA256SUMS              a checksum of every file, which a restore checks first
# A backup is written under <name>.partial and renamed only once whole, so a backup with a plain
# name is always complete. The newest BACKUP_KEEP are kept.
set -eu

name="${BACKUP_NAME:-$(date -u +%Y%m%dT%H%M%SZ)}"
root=/backups
partial="$root/$name.partial"
keep="${BACKUP_KEEP:-3}"
export PGPASSWORD="$(cat /var/run/windops/postgres/password)"
qdrant_key="$(cat /var/run/windops/qdrant/api-key)"

log() { echo "$(date -u +%H:%M:%S) $*"; }

qdrant() {
    path="$1"
    shift
    curl --fail --silent --show-error --cacert "$PGSSLROOTCERT" -H "api-key: $qdrant_key" "$@" "$QDRANT_URL$path"
}

rm -rf "$partial"
mkdir -p "$partial/postgres" "$partial/qdrant"
started=$(date +%s)

log "PostgreSQL logins"
pg_dumpall --globals-only --database=postgres --file="$partial/postgres/globals.sql"
for database in $(psql --dbname=postgres --no-psqlrc --tuples-only --no-align \
    --command="SELECT datname FROM pg_database WHERE datname LIKE 'windops\_%' ORDER BY 1"); do
    log "PostgreSQL $database"
    pg_dump --format=custom --compress=6 --file="$partial/postgres/$database.dump" "$database"
done

for collection in $(qdrant /collections | jq -r '.result.collections[].name' | sort); do
    log "Qdrant $collection"
    snapshot=$(qdrant "/collections/$collection/snapshots?wait=true" -X POST | jq -r '.result.name')
    qdrant "/collections/$collection/snapshots/$snapshot" --output "$partial/qdrant/$collection.snapshot"
    # Qdrant keeps its own copy until told otherwise, which would fill its volume.
    qdrant "/collections/$collection/snapshots/$snapshot?wait=true" -X DELETE >/dev/null
done

(cd "$partial" && find . -type f ! -name SHA256SUMS | sort | xargs sha256sum > SHA256SUMS)
mv "$partial" "$root/$name"
log "Backed up to $name: $(du -sh "$root/$name" | cut -f1), in $(($(date +%s) - started)) s"

# Keep the newest, oldest first out. Names are UTC times, so they sort in time order.
count=$(find "$root" -mindepth 1 -maxdepth 1 -type d -name '2*Z' | wc -l)
for old in $(find "$root" -mindepth 1 -maxdepth 1 -type d -name '2*Z' | sort | head -n "$((count > keep ? count - keep : 0))"); do
    log "Removing the old backup $(basename "$old")"
    rm -rf "$old"
done
# A partial left by a run that was stopped.
find "$root" -mindepth 1 -maxdepth 1 -type d -name '*.partial' ! -name "$name.partial" -exec rm -rf {} +
