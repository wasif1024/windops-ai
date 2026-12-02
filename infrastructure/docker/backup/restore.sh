#!/bin/sh
# Restore a backup that windops-backup wrote (DAT-003, ADR 0055).
#
#   windops-restore <backup> [database or collection ...]
#
# With no names, everything in the backup is restored. Each database is replaced in one
# transaction, so a failed restore leaves it as it was. Pause the services that use a database
# first: `make restore` does.
#
# RESTORE_SUFFIX restores beside the originals instead, as <name><suffix>, without touching them
# or the logins. `make backup-check` uses it to prove a backup restores, and compares the copies.
set -eu

name="$1"
shift
only="$*"
suffix="${RESTORE_SUFFIX:-}"
backup="/backups/$name"
export PGPASSWORD="$(cat /var/run/windops/postgres/password)"
qdrant_key="$(cat /var/run/windops/qdrant/api-key)"

log() { echo "$(date -u +%H:%M:%S) $*"; }
chosen() { [ -z "$only" ] || case " $only " in *" $1 "*) return 0 ;; *) return 1 ;; esac; }
sql() { psql --dbname=postgres --no-psqlrc --tuples-only --no-align --set=ON_ERROR_STOP=1 --command="$1"; }

[ -d "$backup" ] || { echo "No backup named $name" >&2; exit 1; }
started=$(date +%s)
log "Checking $name against its checksums"
(cd "$backup" && sha256sum -c -s SHA256SUMS) || { echo "$name is damaged: a checksum does not match" >&2; exit 1; }

if [ -z "$suffix" ] && [ -z "$only" ]; then
    # Creates any missing login. Existing ones report that they exist, which is expected.
    log "PostgreSQL logins"
    psql --dbname=postgres --no-psqlrc --quiet --file="$backup/postgres/globals.sql" >/dev/null 2>&1 || true
fi

for dump in "$backup"/postgres/*.dump; do
    database=$(basename "$dump" .dump)
    chosen "$database" || continue
    target="$database$suffix"
    # Each service's login owns its database, as provision_postgres.py makes them.
    owner=$(sql "SELECT rolname FROM pg_roles WHERE rolname = '$database'")
    owner="${owner:-$PGUSER}"
    if [ -n "$suffix" ]; then
        sql "DROP DATABASE IF EXISTS \"$target\" WITH (FORCE)" >/dev/null
    fi
    if [ -z "$(sql "SELECT 1 FROM pg_database WHERE datname = '$target'")" ]; then
        sql "CREATE DATABASE \"$target\" OWNER \"$owner\"" >/dev/null
        log "PostgreSQL $target: created"
    fi
    log "PostgreSQL $target"
    pg_restore --dbname="$target" --clean --if-exists --single-transaction --exit-on-error "$dump"
done

for snapshot in "$backup"/qdrant/*.snapshot; do
    [ -e "$snapshot" ] || continue
    collection=$(basename "$snapshot" .snapshot)
    chosen "$collection" || continue
    target="$collection$suffix"
    log "Qdrant $target"
    curl --fail --silent --show-error --cacert "$PGSSLROOTCERT" -H "api-key: $qdrant_key" \
        -F "snapshot=@$snapshot" \
        "$QDRANT_URL/collections/$target/snapshots/upload?priority=snapshot&wait=true" >/dev/null
done

log "Restored $name in $(($(date +%s) - started)) s"
