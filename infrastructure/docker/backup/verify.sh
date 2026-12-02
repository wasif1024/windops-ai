#!/bin/sh
# Prove a backup restores, without touching what is live (DAT-003, ADR 0055).
#
#   windops-verify <backup>
#
# For each database: restore it beside the original as <name>__verify, then compare the backup
# with the copy, each written out as plain SQL. They must be identical. For each collection:
# restore it as <name>__verify, and compare its points with the live collection's. Each copy is
# removed once compared, so only one is ever on disk. Prints one line per item, "match" or
# "differ", and exits non-zero if any differ.
set -eu

name="$1"
backup="/backups/$name"
suffix=__verify
export PGPASSWORD="$(cat /var/run/windops/postgres/password)"
qdrant_key="$(cat /var/run/windops/qdrant/api-key)"
failed=0

sql() { psql --dbname=postgres --no-psqlrc --tuples-only --no-align --set=ON_ERROR_STOP=1 --command="$1"; }
qdrant() {
    path="$1"
    shift
    curl --fail --silent --show-error --cacert "$PGSSLROOTCERT" -H "api-key: $qdrant_key" "$@" "$QDRANT_URL$path"
}
# Plain SQL, less the \restrict lines, whose key is random each time.
plain() { grep -v '^\\\(un\)\{0,1\}restrict ' | sha256sum | cut -d' ' -f1; }
# Every point, by id, with its payload and vector, in a stable order.
points() {
    offset=null
    while :; do
        page=$(qdrant "/collections/$1/points/scroll" -X POST -H 'Content-Type: application/json' \
            -d "{\"limit\": 256, \"offset\": $offset, \"with_payload\": true, \"with_vector\": true}")
        echo "$page" | jq -c -S '.result.points[]'
        offset=$(echo "$page" | jq -c '.result.next_page_offset')
        [ "$offset" != null ] || break
    done | sort | sha256sum | cut -d' ' -f1
}
report() {
    if [ "$2" = "$3" ]; then echo "match $1"; else echo "differ $1"; failed=1; fi
}

for dump in "$backup"/postgres/*.dump; do
    database=$(basename "$dump" .dump)
    RESTORE_SUFFIX=$suffix windops-restore "$name" "$database" >/dev/null
    expected=$(pg_restore --file=- "$dump" | plain)
    restored=$(pg_dump "$database$suffix" | plain)
    sql "DROP DATABASE \"$database$suffix\" WITH (FORCE)" >/dev/null
    report "postgres $database" "$expected" "$restored"
done

for snapshot in "$backup"/qdrant/*.snapshot; do
    [ -e "$snapshot" ] || continue
    collection=$(basename "$snapshot" .snapshot)
    RESTORE_SUFFIX=$suffix windops-restore "$name" "$collection" >/dev/null
    restored=$(points "$collection$suffix")
    live=$(points "$collection")
    qdrant "/collections/$collection$suffix?wait=true" -X DELETE >/dev/null
    report "qdrant $collection" "$live" "$restored"
done

exit "$failed"
