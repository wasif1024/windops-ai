#!/usr/bin/env python3
"""Prove PostgreSQL and Qdrant backups are taken and restore (DAT-003, DEP-006, ADR 0055).

On the cluster, with its real data:

- the nightly CronJob is scheduled;
- a backup now holds every service's database and every collection, and its copy off the node
  matches its checksums;
- every database and collection, restored beside the original, is identical to the backup;
- a damaged backup is refused before anything is changed;
- a real restore replaces a service's database and Qdrant's collection with the backup's, while
  that service is paused, and the service starts again on it. A marker row, changed after the
  backup, proves the data really came back.

It measures how long a backup, a verification and a restore take, for docs/backup-and-restore.md.
It changes only a marker table, which it removes, and adds one backup.
"""

import json
import sys
import time

from scripts.checks.data.postgres import admin_sql
from scripts.setup.backup import (
    CRONJOB,
    LOCAL_BACKUPS,
    NAMESPACE,
    checksums_match,
    contents,
    kubectl,
    restore,
    run_job,
    verify,
    volume_pod,
)
from scripts.setup.backup import backup as take_backup

# A small database that a service reads, and its service.
DATABASE = "windops_asset"
SERVICE = "windops-asset"
MARKER = "backup_check_marker"
DAMAGED = "20000101T000000Z"
failures: list[str] = []
timings: dict[str, float] = {}


def check(condition: bool, message: str) -> None:
    if not condition:
        failures.append(message)
        print(f"not ok - {message}", flush=True)
        return
    print(f"ok - {message}", flush=True)


def timed(label: str, started: float) -> None:
    timings[label] = time.monotonic() - started


def marker(sql: str) -> str:
    """Run SQL on the marker table, as the service's own login, which owns its tables. Return the
    last line, its result, after psql's tag for SET ROLE."""
    return admin_sql(DATABASE, f"SET ROLE {DATABASE}; {sql}").splitlines()[-1]


def table_counts() -> dict[str, int]:
    """Each of the service's tables, by its row count, the marker aside."""
    rows = admin_sql(DATABASE, "SELECT relname FROM pg_stat_user_tables")
    tables = sorted(t for t in rows.splitlines() if t and t != MARKER)
    # Table names come from the catalog, never from input.
    count = 'SELECT count(*) FROM "{}"'
    return {t: int(admin_sql(DATABASE, count.format(t))) for t in tables}


def collections() -> dict[str, int]:
    """Each Qdrant collection, by its point count, read through the Knowledge Service's store."""
    found = {}
    with volume_pod() as pod:
        script = (
            "k=$(cat /var/run/windops/qdrant/api-key); "
            'for c in $(curl -fsS --cacert "$PGSSLROOTCERT" -H "api-key: $k" '
            '"$QDRANT_URL/collections"'
            " | jq -r '.result.collections[].name'); do "
            'n=$(curl -fsS --cacert "$PGSSLROOTCERT" -H "api-key: $k" -X POST '
            '-H "Content-Type: application/json" -d "{\\"exact\\": true}" '
            '"$QDRANT_URL/collections/$c/points/count" | jq \'.result.count\'); echo "$c $n"; done'
        )
        output = kubectl("exec", pod, f"--namespace={NAMESPACE}", "--", "sh", "-c", script)
    for line in output.splitlines():
        name, count = line.split()
        found[name] = int(count)
    return found


def check_schedule() -> None:
    cronjob = json.loads(
        kubectl("get", "cronjob", CRONJOB, f"--namespace={NAMESPACE}", "--output=json")
    )
    spec = cronjob["spec"]
    check(
        spec["schedule"] == "0 2 * * *" and not spec.get("suspend"),
        "backups run nightly at 02:00 UTC",
    )
    check(spec["concurrencyPolicy"] == "Forbid", "one backup runs at a time")


def check_backup() -> str:
    started = time.monotonic()
    name = take_backup()
    timed("backup, and its copy off the node", started)
    items = contents(name)
    databases = admin_sql(
        "postgres", "SELECT datname FROM pg_database WHERE datname LIKE 'windops\\_%'"
    )
    check(set(databases.split()) <= set(items), "the backup holds every service's database")
    check(set(collections()) <= set(items), "the backup holds every Qdrant collection")
    check(checksums_match(LOCAL_BACKUPS / name), "its copy off the node matches its checksums")
    return name


def check_verification(name: str) -> None:
    started = time.monotonic()
    results = verify(name)
    timed("verification of every item", started)
    differ = [item for item, matched in results.items() if not matched]
    check(
        not differ,
        f"all {len(results)} databases and collections restore identically: {differ or ''}",
    )


def check_damaged_backup_is_refused(name: str) -> None:
    """A copy of the backup with one byte changed, under a name of its own."""
    with volume_pod(writable=True) as pod:
        kubectl(
            "exec", pod, f"--namespace={NAMESPACE}", "--", "sh", "-c",
            f"cp -r /backups/{name} /backups/{DAMAGED} && "
            f"printf x >> /backups/{DAMAGED}/postgres/{DATABASE}.dump",
        )  # fmt: skip
    marker("UPDATE backup_check_marker SET note = 'after'")
    succeeded, log = run_job("windops-restore-damaged", ["windops-restore", DAMAGED, DATABASE])
    check(not succeeded and "damaged" in log, "a damaged backup is refused")
    check(marker("SELECT note FROM backup_check_marker") == "after", "and nothing is changed")
    with volume_pod(writable=True) as pod:
        kubectl("exec", pod, f"--namespace={NAMESPACE}", "--", "rm", "-rf", f"/backups/{DAMAGED}")


def check_restore(name: str, tables: dict[str, int], points: dict[str, int]) -> None:
    marker("DELETE FROM backup_check_marker; INSERT INTO backup_check_marker VALUES ('changed')")
    started = time.monotonic()
    timings["services paused for the restore"] = restore(name, [DATABASE, *points])
    timed("restore in all, with its checks", started)
    check(marker("SELECT note FROM backup_check_marker") == "before",
          "a restore brings back the data as it was at the backup")  # fmt: skip
    check(table_counts() == tables, f"every table in {DATABASE} has its rows again")
    check(collections() == points, "every collection has its points again")
    ready = kubectl("get", "deployment", SERVICE, "--namespace=windops-application",
                    "--output=jsonpath={.status.readyReplicas}")  # fmt: skip
    check(ready.strip() not in ("", "0"), f"{SERVICE} starts again on the restored database")


def main() -> int:
    marker(f"DROP TABLE IF EXISTS {MARKER}; CREATE TABLE {MARKER} (note text); "  # noqa: S608
           f"INSERT INTO {MARKER} VALUES ('before')")  # fmt: skip
    try:
        check_schedule()
        tables, points = table_counts(), collections()
        name = check_backup()
        check_verification(name)
        check_damaged_backup_is_refused(name)
        check_restore(name, tables, points)
    finally:
        marker(f"DROP TABLE IF EXISTS {MARKER}")
    print("\nHow long each took:")
    for label, seconds in timings.items():
        print(f"  {label}: {seconds:.0f} s")
    if failures:
        print(f"{len(failures)} failed", file=sys.stderr)
        return 1
    print("Backups are taken, copied off the node, and restore exactly")
    return 0


if __name__ == "__main__":
    sys.exit(main())
