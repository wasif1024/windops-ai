# Recovery procedures

What to do when the platform itself is in trouble, rather than one service. Each of these has happened on the local
cluster, and each procedure is the one that brought it back. See [the runbooks](README.md) for single alerts.

## A restart storm

**Signs.** Many pods restart together, `make firing` shows
[WindopsPodRestarting](platform.md#windopspodrestarting) across namespaces, `kubectl` answers slowly or with
`TLS handshake timeout`, and the node's load is far above its 6 CPUs:

```text
minikube -p windops ssh -- cat /proc/loadavg
```

**Why.** A Python service costs a few CPU-seconds to start. When many start at once, after a release, a PostgreSQL
restart, or beside a heavy build, they starve each other, miss their probes, and are restarted again. ADR 0051 made
this rare. On 2026-12-03 a rebuild of every image beside the whole platform, with the node out of swap, still drove
the load past 300.

**Recover.**

1. Stop whatever started it: a build (`make images`), a long check, a load test.
2. Check for [expired system tokens](#expired-system-tokens), which look the same.
3. `make pause-workloads`: the application, MCP and observability workloads go to 0, and their replicas are saved.
   The data stores, Keycloak, the gateway and the system services keep running.
4. Wait for the load to fall below 10, usually two or three minutes.
5. Finish what needed the room, if anything, such as the rebuild.
6. `make resume-workloads`: they come back four at a time, each batch ready before the next, with the load shown
   after each.

Rehearsed on 2026-12-03: 33 workloads paused, then back in nine batches, every one ready, with the load near 12
throughout. The same steps, done by hand, ended the storm that morning.

**Confirm:** `make firing` shows no restarts rising, and every pod is ready.

## Expired system tokens

**Signs.** After about three days of uptime, system pods (cert-manager, the metrics server, Cilium's operator) restart
often, new pods may stay in `ContainerCreating`, `kubectl exec` hangs, and the API server logs
`service account token has expired`:

```text
kubectl --context windops logs kube-apiserver-windops --namespace kube-system --since=60s | grep "token has expired"
```

**Recover.** Restart the system workloads, so they mount fresh tokens:

1. `kubectl --context windops rollout restart deployment,daemonset --namespace kube-system`, and the same for
   `--namespace cert-manager`.
2. The new Cilium operator stays `Pending` until the old pod is deleted, as both want the same host port on one node.
   Delete the old one.
3. Delete the `storage-provisioner` pod in `kube-system`, then bring it back with
   `minikube -p windops addons enable storage-provisioner`; it does not return by itself.

**Confirm:** the API server logs no expired tokens, and the node's load falls.

## The node disk is full

**Signs.** The node runs inside Docker Desktop, whose one disk also holds every image and the build cache. Near full,
failures look unrelated: Loki refuses logs (`Ingester is shutting down`) above 90%, Fluent Bit is never ready, and
PostgreSQL stops on `No space left on device`.

```text
minikube -p windops ssh -- df -h /
```

**Recover.** Over about 80%, free build cache, which holds no data:

1. In the node: `minikube -p windops ssh -- "docker builder prune -f; docker image prune -f"`.
2. On the Mac: `docker builder prune -f`.

Together these once freed 26 GB. Never delete volumes to make room: they hold the databases.

**Confirm:** `df` shows room again, and Loki, Fluent Bit and PostgreSQL are ready.

## PostgreSQL out of connections

**Signs.** Services log `too many clients`, or `too many connections for role`, and fail together.

**Why.** Each login may use only its share of connections, and the shares fit the server
([ADR 0056](../adr/0056-a-connection-budget-for-postgresql.md)), so one service that runs away is refused alone. If
every service fails, the limits are missing, or the server allows fewer connections than the budget expects.

**Recover.**

1. `make connection-budget` shows each share and the total.
2. See who holds what:

   ```text
   kubectl --context windops exec windops-postgres-0 --namespace windops-data -- psql --username=windops_admin \
     --dbname=postgres --command="SELECT usename, state, count(*) FROM pg_stat_activity GROUP BY 1, 2 ORDER BY 3 DESC"
   ```

3. A login at its share: that service is slow or leaking connections. Its own logs say which; restart it once found.
4. Limits missing, as after a restore of the logins: `make postgres-provision` sets them again.

**Confirm:** `make connections-check` passes.

## Restore from a backup

When a database or collection is lost or damaged, or a release left data that cannot be fixed forward.

1. `make backups` lists what there is, newest last, on the cluster and in `backups/`.
2. `make restore BACKUP=<name> ONLY="windops_<service>"` restores one database, pausing only its service. Without
   `ONLY`, everything is restored.
3. Everything after the backup is lost from what is restored. Say so to the tenants affected.

The steps, and how each is proven, are in [backup and restore](../backup-and-restore.md).

**Confirm:** the service is ready, and its own check passes, such as `make asset-check` for `windops_asset`.

## Rebuild after losing the cluster

When the cluster is gone, or beyond repair. The data comes back from `backups/`, which is kept off the node.

1. Keep `infrastructure/minikube/secrets.local.*`: the backup's logins carry those passwords, and the signing key
   signs the images.
2. Follow [after losing the cluster](../backup-and-restore.md#after-losing-the-cluster): `make cluster`,
   `make images`, `make secrets`, `make infra`, then `make restore BACKUP=<the newest>`, `make migrate` and
   `make services`.
3. `make gateway`, then `make gateway-routes`. The gateway's routes live in its etcd, which backups do not hold, as
   `make gateway-routes` writes them again from the repository.

**Confirm:** `make firing` is quiet, `make connections-check` passes, and `make backup-check` passes on the restored
data.
