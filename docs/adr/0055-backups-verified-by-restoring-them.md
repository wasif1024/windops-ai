# ADR 0055: Nightly backups, copied off the node, and verified by restoring them

**Status:** Accepted, 2026-12-02, for M14.3.

## Context

DAT-003 asks that PostgreSQL and Qdrant backup and restore be tested and documented; DEP-006, that stateful
data have documented restore procedures. ADR 0003 promised scheduled backups, tested by restoring them.

Until now there were only manual commands in each store's README, proven on a test table and a test
collection. Nothing ran on a schedule, nothing left the node, and no one had restored the real data.

## Decision

**A nightly CronJob backs up every database and every collection.**
- `windops-backup`, in `windops-data`, at 02:00 UTC, one run at a time.
- `pg_dumpall --globals-only` captures the logins, `pg_dump` each `windops_` database, and Qdrant's snapshot
  API each collection.
- It writes to a volume of its own, under a temporary name, and renames the backup only once it is whole, with
  `SHA256SUMS`. It keeps the newest three.
- Its image is the PostgreSQL server's own, pinned by digest, so `pg_dump` is exactly the server's version.
  It adds `curl` and `jq` at pinned versions. It is built and signed by `make images` (ADR 0054).
- It reads the administrator's password, Qdrant's key, and only the CA certificate, never a server's key. It
  checks each server's certificate. Network policy lets it reach the two stores and nothing else (ADR 0047).
  To make that work, the policy generator now reads CronJobs.

**`make backup` copies a backup off the node.** The volume is on the same machine as the data, so a backup
that stays there does not survive losing it. The copy, in `backups/`, is checked against its checksums on
arrival.

**`make restore` replaces only what it restores, safely.**
- It checks every checksum before it changes anything.
- It pauses the services whose data it replaces, and only those.
- It replaces each database in one transaction (`pg_restore --clean --single-transaction`), so a failure leaves
  it as it was.
- After the cluster is lost, it copies the backup back from `backups/` first.

**A backup is proven by restoring it.**
- `windops-verify` restores every database and collection beside the original.
- It compares each database with the backup, written out as plain SQL, and each collection's points with the
  live ones, then removes the copy. Nothing live is touched.
- `make backup-check` adds a refused damaged backup, and a real restore of a service's database and the
  collection, proven by a marker row changed after the backup.

## Consequences

- A backup of the local data is about 690 MB and takes about two minutes. Verifying it takes about 25 minutes,
  almost all of it the Telemetry database, which holds 7.4 GB of load-test samples.
- The recovery point is a day, or the last `make backup`. Restoring needs the services that use the data
  paused, so the recovery time is the restore's plus their start.
- **Found while proving it:** under the heavy I/O of the verification, the services' pools together reached
  PostgreSQL's 100 connections. Each service allows up to 10, so together they can ask for over 200. M14.3b
  sizes the pools against a budget.
- In Azure, the managed PostgreSQL's own backups and point-in-time restore replace the CronJob for databases
  (ADR 0005), and Qdrant's snapshots go to Blob Storage. Phase 15 proves a restore there.
