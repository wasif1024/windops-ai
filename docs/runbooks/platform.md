# Platform alerts

Runbooks for the alerts the **platform** owner receives: services, data stores, events and backups. Each says what the
alert means, what to look at, what to do, and how to know it is over. See [how to use the runbooks](README.md).

The commands under **Check** only read, and `make runbooks-check` runs every one of them on the cluster.

## WindopsTargetDown

**Critical.** Prometheus could not scrape a workload for 5 minutes: it is down, not ready, or cannot be reached.

**Check**

```sh
make metric QUERY='up == 0'
kubectl --context windops get pods --all-namespaces --field-selector=status.phase!=Running,status.phase!=Succeeded
```

**Fix**

- A pod that is `Pending` cannot be placed: run `kubectl --context windops describe pod <pod> --namespace <namespace>`
  and read its events. Too little CPU or memory on the node is [a restart storm](recovery.md#a-restart-storm) or
  [a full disk](recovery.md#the-node-disk-is-full) in the making.
- A pod that is `ImagePullBackOff`, or refused with `no matching signatures`, has an image that is not signed by this
  platform's key. Run `make images`, which signs what it publishes ([ADR 0054](../adr/0054-signed-images-checked-at-admission.md)).
- A pod in `CrashLoopBackOff` is [WindopsPodRestarting](#windopspodrestarting).
- A running pod that still cannot be scraped is usually a network policy: `make network-policies` regenerates them
  from the calls each workload makes ([ADR 0047](../adr/0047-network-policies-generated-from-the-calls-made.md)).

**Confirm:** `make metric QUERY='up == 0'` answers `No series match`.

## WindopsCircuitBreakerOpen

**Warning.** A workload's breaker for one dependency has been open for 5 minutes: the dependency failed often enough
that calls to it are refused at once, and the workload uses its fallback.

**Check**

```sh
make metric QUERY='max by (workload, dependency) (windops_circuit_breaker_state) == 2'
```

**Fix**

- The breaker is a symptom. Find the dependency it names: a WindOps service, or a provider (Claude, Tavily,
  Open-Meteo, LangSmith). The [service map](../service-map.md) says what each caller does while it is open.
- For a WindOps service, look at its pods and logs: `make logs NAME=windops-<service>`. It is usually also
  [WindopsTargetDown](#windopstargetdown) or [WindopsServiceErrors](#windopsserviceerrors).
- For a provider, see [WindopsAgentRunsPausedClaudeDown](agents.md#windopsagentrunspausedclaudedown) or
  [WindopsWeatherStale](fleet.md#windopsweatherstale).
- Nothing needs resetting. The breaker lets a probe through after its cool-down, and closes when calls succeed.

**Confirm:** the query above answers `No series match`; the state is 0 (closed) again.

## WindopsBulkheadRejecting

**Warning.** A workload has refused calls to one dependency for 5 minutes, because that dependency's bulkhead (32 in
flight, 16 waiting) was full ([ADR 0045](../adr/0045-a-bulkhead-in-every-breaker-and-a-worker-limit.md)).

**Check**

```sh
make metric QUERY='sum by (workload, dependency) (rate(windops_bulkhead_rejections_total[5m])) > 0'
make metric QUERY='histogram_quantile(0.95, sum by (workload, le) (rate(windops_rpc_server_duration_seconds_bucket[10m])))'
```

**Fix**

- If the dependency got slow (the second query, for its workload), calls hold their slots longer: fix the slowness,
  as in [WindopsServiceSlow](#windopsserviceslow).
- If the load is real and lasting, give the dependency more replicas:
  `kubectl --context windops scale deploy/windops-<service> --namespace <namespace> --replicas=2`. Locally the node
  holds about one replica of each ([capacity](../capacity/README.md)).
- Raise a bulkhead's limit in code only from a measurement: `make load-test`, then the workload's `BulkheadConfig`.

**Confirm:** the first query answers `No series match`.

## WindopsPodRestarting

**Warning.** A pod has restarted 3 times or more in 6 hours. Kubernetes keeps restarting a crashing pod, so this is
the alert that notices.

**Check**

```sh
make metric QUERY='sum by (namespace, pod) (increase(kube_pod_container_status_restarts_total{namespace=~"windops-.*"}[6h])) >= 3'
kubectl --context windops get pods --all-namespaces --sort-by=.status.containerStatuses[0].restartCount
```

**Fix**

- Many pods at once, with the node's load high, is [a restart storm](recovery.md#a-restart-storm). Follow that, not
  this.
- For one pod, see why it last stopped:
  `kubectl --context windops describe pod <pod> --namespace <namespace>`, under `Last State`.
  - `OOMKilled`: it needs more memory than its limit. Measure with `make capacity`, then raise the limit in its
    Deployment ([ADR 0051](../adr/0051-sizes-from-measurement-and-starts-that-finish.md)).
  - `Error`: read what it said before it stopped:
    `kubectl --context windops logs <pod> --namespace <namespace> --previous`.
  - Probe failures: it starts too slowly, or is starved of CPU. ADR 0051 gives every service a 180-second start.
- A release that started this is rolled back: [roll back a release](operations.md#roll-back-a-release).

**Confirm:** the restart count stops rising. The alert clears once fewer than 3 restarts fall in its 6-hour window.

## WindopsServiceErrors

**Warning.** More than 5% of a service's calls have failed with a server fault for 10 minutes. A caller's own
refusals, such as `PERMISSION_DENIED` or `INVALID_ARGUMENT`, are not counted.

**Check**

```sh
make metric QUERY='sum by (workload, rpc_method, rpc_status) (rate(windops_rpc_server_duration_seconds_count{rpc_status=~"UNAVAILABLE|INTERNAL|UNKNOWN|DEADLINE_EXCEEDED|DATA_LOSS"}[10m])) > 0'
```

**Fix**

- Read the service's errors: `make logs NAME=windops-<service>`. Each log line carries a trace ID; Grafana's Tempo
  shows that call through every service (`make observability-forward`, then http://127.0.0.1:3000).
- `UNAVAILABLE` usually means something it calls is down: look for [an open breaker](#windopscircuitbreakeropen) or
  [a data store down](#windopsdatastoredown).
- `DEADLINE_EXCEEDED` means it, or something it calls, is slow: [WindopsServiceSlow](#windopsserviceslow).
- `INTERNAL` after a release is a defect: [roll back the release](operations.md#roll-back-a-release).

**Confirm:** the query answers `No series match`, or only a trickle well under 5% of calls.

## WindopsServiceSlow

**Warning.** A call's p95 has been over 5 seconds for 10 minutes. Streams and Sandbox tasks are left out, as they
last as long as they must.

**Check**

```sh
make metric QUERY='histogram_quantile(0.95, sum by (workload, rpc_method, le) (rate(windops_rpc_server_duration_seconds_bucket{rpc_method!~".*(Stream|Watch|RunTask).*"}[10m]))) > 5'
kubectl --context windops top pods --all-namespaces --sort-by=cpu
```

**Fix**

- A pod near its CPU limit is throttled. Measure with `make capacity`; raise the limit, never the request
  ([ADR 0051](../adr/0051-sizes-from-measurement-and-starts-that-finish.md)).
- A service waiting for PostgreSQL may have used its pool: its connections are limited to its share
  ([ADR 0056](../adr/0056-a-connection-budget-for-postgresql.md)). See
  [PostgreSQL out of connections](recovery.md#postgresql-out-of-connections).
- A slow dependency shows in the same query for the dependency's own workload. Fix that one first.

**Confirm:** the first query answers `No series match`.

## WindopsDeadLetterMessages

**Warning.** A message reached the dead-letter stream in the last hour: a consumer could not handle it after its
retries, or it was malformed.

**Check**

```sh
make dead-letters
```

**Fix**

- Follow [handle a dead letter](../events.md#handle-a-dead-letter). Each line above names the consumer, the subject
  and why it failed, never the message's contents.
- Dead letters are kept for 30 days.

**Confirm:** no new dead letter arrives. The alert clears an hour after the last one.

## WindopsOutboxBacklog

**Warning.** A service has had events waiting in its outbox for over 5 minutes. Its changes are saved, but their
events have not reached JetStream yet ([events](../events.md)).

**Check**

```sh
make metric QUERY='max by (workload) (windops_outbox_oldest_waiting_seconds) > 0'
kubectl --context windops get pods --namespace windops-data --selector=app.kubernetes.io/name=windops-nats
```

**Fix**

- JetStream down or unreachable is the usual cause: see [WindopsDataStoreDown](#windopsdatastoredown). Nothing is
  lost; the relay sends the backlog in order once JetStream answers.
- If JetStream is healthy, the service's relay is stuck: read `make logs NAME=windops-<service>`, then restart it,
  `kubectl --context windops rollout restart deploy/windops-<service> --namespace <namespace>`.
- A publisher at its JetStream limits is refused. `make nats-check` proves the limits.

**Confirm:** the oldest waiting age falls to 0.

## WindopsOutboxRowsSetAside

**Warning.** A service set aside outbox rows it cannot read, so the rest could still be sent. Those rows' events
have not been published.

**Check**

```sh
make metric QUERY='max by (workload) (windops_outbox_failed) > 0'
```

**Fix**

- See the rows in the service's database. The database is the service's name with `windops_`, such as
  `windops_asset`:

  ```text
  kubectl --context windops exec windops-postgres-0 --namespace windops-data -- psql --username=windops_admin \
    --dbname=windops_<service> --command="SELECT sequence, subject, failure_type, failed_at FROM outbox_events WHERE failed_at IS NOT NULL"
  ```

- `failure_type` says why. A row written by an older or newer version than the relay understands is a contract
  defect ([gRPC contracts](../grpc-contracts.md)): fix and release the service first.
- Then send them again by clearing the mark. The relay picks them up in order:
  `UPDATE outbox_events SET failed_at = NULL, failure_type = NULL WHERE failed_at IS NOT NULL`.

**Confirm:** the query answers `No series match`, and `make dead-letters` shows nothing new from those events.

## WindopsConsumerLag

**Warning.** A consumer has had over 1000 messages waiting for 10 minutes: it is down, too slow, or failing each
message.

**Check**

```sh
make metric QUERY='max by (consumer_name, stream_name) (jetstream_consumer_num_pending) > 0'
```

**Fix**

- The consumer's name says which service owns it. Check that service's pods and logs, `make logs NAME=windops-<service>`.
- A consumer that fails every message sends them on to the dead-letter stream:
  [WindopsDeadLetterMessages](#windopsdeadlettermessages).
- A consumer that is only slow catches up with another replica, if the service runs more than one.

**Confirm:** the pending count falls, and stays below 1000.

## WindopsDataStoreDown

**Critical.** PostgreSQL, Redis, Qdrant or JetStream has had no ready replica for 2 minutes. Every service that uses
it fails, or falls back, meanwhile.

**Check**

```sh
kubectl --context windops get pods --namespace windops-data
kubectl --context windops get pvc --namespace windops-data
```

**Fix**

- `describe` the pod and read its events and last state. Then its logs:
  `kubectl --context windops logs <pod> --namespace windops-data --previous`.
- PostgreSQL that will not start on `No space left on device` is [a full disk](recovery.md#the-node-disk-is-full).
- PostgreSQL killed for memory has too many connections for its limit: its budget is in
  [ADR 0056](../adr/0056-a-connection-budget-for-postgresql.md).
- A store whose data is lost or damaged is restored from the last backup:
  [restore from a backup](recovery.md#restore-from-a-backup).
- Once it is back, services reconnect by themselves. Check with `make firing` that the breakers close.

**Confirm:** each pod in `windops-data` is `Running` and ready, and the alert clears.

## WindopsBackupMissed

**Warning.** No nightly backup has succeeded for over 26 hours. The backup runs at 02:00 UTC
([ADR 0055](../adr/0055-backups-verified-by-restoring-them.md)), so a night was missed.

**Check**

```sh
kubectl --context windops get cronjob windops-backup --namespace windops-data
kubectl --context windops get jobs --namespace windops-data --sort-by=.metadata.creationTimestamp
make backups
```

**Fix**

- A failed job shows its reason in its logs:
  `kubectl --context windops logs job/<job> --namespace windops-data`. A full backup volume, or a database it could
  not reach, are the usual causes.
- A job that never started, with no failure, means the CronJob missed its time: the node was starved, as in
  [a restart storm](recovery.md#a-restart-storm). It starts only within an hour of 02:00.
- Back up now, from the CronJob, so its record counts:

  ```text
  kubectl --context windops create job --from=cronjob/windops-backup windops-backup-<date> --namespace windops-data
  ```

  `make backup` takes a backup too and copies it off the node, but it does not run as the CronJob, so this alert stays
  until the next scheduled one succeeds.

**Confirm:** `make metric QUERY='time() - kube_cronjob_status_last_successful_time'` is small, and `make backups` lists
the new backup.
