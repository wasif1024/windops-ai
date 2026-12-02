# Backup and restore

How PostgreSQL and Qdrant are backed up, how to restore them, and how both are proven (DAT-003, DEP-006,
[ADR 0055](adr/0055-backups-verified-by-restoring-them.md)). Redis holds only caches, and NATS only events
in flight, so neither is backed up.

## What a backup holds

Each backup is a directory named by its UTC time, such as `20261202T020000Z`:

| File | What it is |
| --- | --- |
| `postgres/globals.sql` | Every login, with its password hash, from `pg_dumpall --globals-only` |
| `postgres/<database>.dump` | Each `windops_` database, from `pg_dump` in its custom format |
| `qdrant/<collection>.snapshot` | Each collection, as Qdrant's own snapshot |
| `SHA256SUMS` | A checksum of every file. Every restore checks it first |

A backup holds every tenant's data and every login's password hash. Treat a copy as you would the
database itself.

## When backups are taken

- **Nightly at 02:00 UTC,** by the CronJob `windops-backup` in `windops-data`. It keeps the newest three
  on the volume `windops-backups`. A night missed while the cluster was stopped is skipped.
- **On demand,** with `make backup`. It also copies the backup off the node into `backups/`, which git
  ignores. Take one before anything risky, such as a migration or `make clean`.

The volume is on the same machine as the data. **Only the copy in `backups/` survives losing the cluster**,
so keep `backups/` somewhere safe, or run `make backup` regularly.

## Restore

```bash
make backups                                           # what there is, on the cluster and in backups/
make restore BACKUP=20261202T020000Z                   # everything
make restore BACKUP=20261202T020000Z ONLY="windops_asset"   # one database, or a collection
```

`make restore`:

1. copies the backup onto the cluster from `backups/` if it is not there;
2. checks every file against `SHA256SUMS`, and stops before changing anything if one differs;
3. pauses the services whose data it replaces, such as Asset for `windops_asset`, and Knowledge for a
   collection;
4. replaces each database in one transaction, so a failure leaves that database as it was, and each
   collection from its snapshot;
5. starts the paused services again.

Everything that happened after the backup is lost from what is restored. Other services keep running. They
may briefly see errors from the paused ones, and retry.

### After losing the cluster

1. `make cluster`, `make images`, `make secrets` and `make infra`, as in [deployment](deployment.md). The
   secrets files in `infrastructure/minikube/` must be the ones from before, since the backup's logins
   carry their passwords.
2. `make restore BACKUP=<the newest in backups/>`. Without `ONLY`, it also restores the logins.
3. `make migrate` and `make services`.

## How it is proven

`make backup-check` runs on the cluster's real data:

- the CronJob is scheduled nightly, one run at a time;
- a backup now holds every database and collection, and its copy off the node matches its checksums;
- every database, restored beside the original, is written out identically to the backup, and every
  collection has the same points, payloads and vectors;
- a backup with one byte changed is refused, and nothing changes;
- a real restore of `windops_asset` and Qdrant's collection, with Asset and Knowledge paused, brings back a
  marker row changed after the backup, every table's rows and every point, and Asset starts again on it.

`tests/test_backup.py` keeps the CronJob restricted, its access to only the two stores, its image the
server's own, and the order of each script's steps.

## How long it takes

Measured by `make backup-check` on the local cluster on 2 December 2026, with 23 databases (7.4 GB, almost
all Telemetry's load-test samples) and one collection. A backup is 690 MB.

| Step | Time |
| --- | --- |
| A backup | 2 to 9 minutes; longer while the node is busy |
| Copying it off the node | About 1 minute |
| Verifying every database and collection | 19 to 25 minutes, almost all Telemetry |
| Restoring `windops_asset` and the collection | 6 to 10 seconds |
| Services paused for that restore | About 27 seconds |

- **Recovery point:** up to 24 hours from the nightly backup, or the last `make backup`.
- **Recovery time:** about the restore's time, plus starting the paused services.

## In Azure

Azure Database for PostgreSQL keeps its own backups, with point-in-time restore for 7 days (ADR 0005), and
Phase 15 tests a restore there. Qdrant's snapshots go to Blob Storage.
