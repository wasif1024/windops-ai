# Operating procedures

Routine work on a running platform, done on purpose. Each procedure says how to know it worked. For the first
deployment, see [deployment](../deployment.md); for alerts and recovery, see [the runbooks](README.md).

The commands use the local cluster's context, `windops`. On Azure, the pipeline deploys and proves staging
([Azure DevOps](../azure-devops.md)), and `make azure-logs` reads its logs.

## Start and stop the platform

- `make cluster-stop` stops the cluster and frees the laptop's memory, keeping every database and volume.
- `make cluster` starts it again. Services take a few minutes to become ready: each costs a few CPU-seconds to start
  ([ADR 0051](../adr/0051-sizes-from-measurement-and-starts-that-finish.md)).
- `make cluster-delete` removes the cluster and all its data. Take a backup first, with `make backup`, which copies it
  into `backups/` off the node.

**Confirm:** `make smoke-test` passes, in seconds, and `make firing` shows nothing new.

## Deploy a release

1. Read the release's migrations, if any: a migration changes a schema the previous release must still work with, or
   the release cannot be rolled back without a restore (below).
2. Locally, before a rebuild of every image, give the node room: a full rebuild beside the whole platform once
   starved it into [a restart storm](recovery.md#a-restart-storm). Run `make pause-workloads` first, and
   `make resume-workloads` afterwards.
3. `make images` builds every image, then pushes and signs each changed one and points its Deployments at the new
   digest ([ADR 0054](../adr/0054-signed-images-checked-at-admission.md)). An unsigned image is refused at admission.
4. If the release changes a schema, `make migrate` runs each service's migration Job once, before the services use it.
5. A change to manifests, rather than code, is applied with `make services`, `make infra` or `make gateway-routes`,
   whichever holds it.

**Confirm:** `make smoke-test` passes, `make firing` shows nothing new, and the release's own check passes, as
[deployment](../deployment.md) lists.

## Roll back a release

Each Deployment keeps its previous versions, each on a signed image pinned by digest, so going back is admitted.

```text
kubectl --context windops rollout undo deploy/windops-<service> --namespace <namespace>
kubectl --context windops rollout status deploy/windops-<service> --namespace <namespace>
```

- `rollout history` lists the versions; `--to-revision=<n>` goes further back.
- A release that ran a migration is rolled back in code only. Its schema stays. If the previous code cannot work with
  it, [restore the database from a backup](recovery.md#restore-from-a-backup) taken before the release.
- Rolling forward again is the same command, or `make images`.

Rehearsed on 2026-12-03 with `windops-sample-responder`: back to the previous digest, ready, then forward again.

On Azure the pipeline's Release stage does this by itself: a release that is not ready in time is rolled back,
and the stage fails ([ADR 0067](../adr/0067-rolling-releases-and-rollback-on-aks.md)). `make azure-release` runs the same
rolling release and broken release against the deployed platform.

**Confirm:** the image's digest, from `kubectl --context windops get deploy windops-<service> --namespace <namespace>
--output=jsonpath='{.spec.template.spec.containers[0].image}'`, is the one before the release.

## Change a setting

1. Change the `WINDOPS_` setting in `.env`. [`.env.example`](../../.env.example) lists each one and what it does.
2. `make config` puts the settings into the cluster's `windops-settings` ConfigMap and restarts what reads them.

A setting is never a secret: a ConfigMap is not secret. Secrets go through `make secrets`.

**Confirm:** `kubectl --context windops get configmap windops-settings --namespace <namespace> --output=yaml` holds the
new value, and the restarted services are ready.

## Scale a workload

```text
kubectl --context windops scale deploy/windops-<service> --namespace <namespace> --replicas=<n>
```

- Locally the node holds one replica of each service. A Deployment applied by hand comes up with 2; scale it back to
  1, or the node overloads ([capacity](../capacity/README.md)).
- The production-style example scales on CPU by itself ([ADR 0049](../adr/0049-autoscalers-on-cpu-and-round-robin-grpc.md)).
- A service with more replicas uses more PostgreSQL connections. Its share grows with them, so run
  `make connection-budget`, then `make postgres-provision` ([ADR 0056](../adr/0056-a-connection-budget-for-postgresql.md)).

**Confirm:** `kubectl --context windops get deploy windops-<service> --namespace <namespace>` shows the replicas ready.

## Give a service more database connections

1. Set `WINDOPS_DATABASE_POOL_SIZE` and `WINDOPS_DATABASE_MAX_OVERFLOW` in the service's Deployment.
2. `make connection-budget` shows every share, and fails if they no longer fit `max_connections`. Make the room
   elsewhere, or raise `max_connections` and PostgreSQL's memory with it.
3. Deploy the Deployment, then `make postgres-provision` sets the login's new limit. In that order: a limit lower than
   the pool still running would refuse it.

**Confirm:** `make connections-check` passes.

## Rotate a secret

**A service's PostgreSQL password.** Each is generated once and kept in
`infrastructure/minikube/secrets.local.postgres.env`, which git ignores.

1. Delete the service's line from that file.
2. `make secrets` generates a new password and puts it in the service's Secret.
3. `make postgres-provision` sets it on the login. From now the old one is refused.
4. Restart the service, so it reads the new one:
   `kubectl --context windops rollout restart deploy/windops-<service> --namespace <namespace>`.

Rehearsed on 2026-12-03 with the PostgreSQL MCP's login: `make connections-check` signed in with the new password, and
the service started with no authentication errors.

**A provider's key**, such as `ANTHROPIC_API_KEY`, `TAVILY_API_KEY` or `LANGSMITH_API_KEY`. Replace it in `.env`, then
`make secrets`, and restart what uses it. Revoke the old key in the provider's console afterwards.

**The image signing key.** The policy controller trusts one public key, so every image must be signed with the new
key before the policy changes to it, or no pod can start again.

1. Move `infrastructure/minikube/secrets.local.cosign.*` out of the repository, kept until the end.
2. With the node given room, as for a release, run `make images`. It creates the new key pair, and signs every image
   with it, beside the old signatures.
3. `make secrets` gives the policy controller the new public key.
4. `make signing-check` proves only signed images run.

This one is not yet rehearsed. Do it when nothing else is changing, and keep the old key until step 4 passes.

**Confirm:** each procedure's own check, above.

## Certificates

cert-manager issues every certificate from the cluster's own CA and renews each before it expires, for mutual TLS
between services and TLS to every data store. Nothing needs doing. `make mtls-check` and `make data-tls-check` each
force a real renewal and prove the calls go on.

## Back up and restore

Backups run nightly at 02:00 UTC, and `make backup` takes one now. Restores, and how each is proven, are in
[backup and restore](../backup-and-restore.md). In short:

- `make backups` lists them, on the cluster and in `backups/`;
- `make restore BACKUP=<name>` restores every database, pausing what uses each;
- `make restore BACKUP=<name> ONLY="windops_asset"` restores one.

**Confirm:** `make backup-check` restores every database beside the original and compares them, then restores one for
real.
