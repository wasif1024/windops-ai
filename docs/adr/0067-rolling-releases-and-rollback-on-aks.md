# ADR 0067: Rolling releases with no downtime on AKS, and a broken one rolled back by itself

**Status:** Accepted, 2026-12-08, for Phase 15 step 6b (M15.8).

## Context

M15.8 asks for migrations, then a rolling deployment, with a manual approval and a way back. The approval is the
`windops-staging` environment's, before Deploy. The Platform stage runs the migrations and applies the services, but
on a new cluster each run, so nothing has ever been rolled from one revision to the next on AKS, and nothing showed
that a release that fails is undone.

Every Deployment of ours already rolls one pod at a time and keeps the old one until the new one is ready
(`maxSurge: 1`, `maxUnavailable: 0`). The console's Deployment left this to Kubernetes' defaults, which give the same
result only while it runs one replica. No pod paused before stopping. When a pod is told to stop, its Service may go on
sending it calls for a moment, until every node has seen it leave the endpoints. The services stop gracefully, but at
once, and APISIX, which is nginx, exits on SIGTERM without waiting. Those calls would fail.

## Decision

**A Release stage after Flow**, in two jobs, each within a hosted job's hour:

1. `make azure-migrate` runs each service's migrations again, signed in as the service, before any release rolls.
   They are at their head already, so this proves the order more than it changes anything.
2. `make azure-release` runs [`scripts/checks/release.py`](../../scripts/checks/release.py):
   - **A rolling release.** Every Deployment in windops-system, windops-application and windops-mcp is rolled to a new
     revision, four at a time, so the nodes need room for only four extra pods. Its pod template gains a
     `windops.io/release` label and its history a `kubernetes.io/change-cause`. Each must be ready within ten
     minutes.
   - **A broken release.** Web BFF, which every API call goes through, is released with `WINDOPS_LOG_LEVEL=VERBOSE`,
     a setting every service refuses at start. Its new pod exits, so it never becomes ready. After three minutes the
     release is rolled back with `kubectl rollout undo`, and the check confirms the bad setting is gone and every
     replica is ready again.
   - **A watcher throughout.** Every second it asks the public address, through the WAF, for the console, the sign-in
     page's configuration, and a signed-in operator's identity and fleet from Web BFF. Not one request may fail,
     during either release.
3. The smoke test runs again.

**Any release that does not become ready is rolled back the same way.** The rolling release and the broken one share
one function: change, wait, and on failure undo, wait for the old revision, and fail. So a later release that breaks
in this stage leaves the platform on its previous revision, not half rolled.

**Each pod pauses ten seconds before it stops.** The deploy adds a `preStop` sleep to every container of every
Deployment on Azure. Kubernetes' own sleep action needs no shell in the image, so it works in the distroless images.
The pause sits within the 30-second grace period. APISIX looks up an upstream's address again after two seconds, whatever the DNS record's TTL, so it has moved to the new pod well before the old one stops (see the first run, below). The console's Deployment now names its strategy like the others.

**The new revisions run the same images.** One run makes one build, so the rolling release rolls each Deployment to
the same signed images under a new revision. That exercises everything a release depends on: admission by the policy
controller, startup and readiness probes, the surge and the drain, and the Services' endpoints. The next commit's run
rolls its own images in the same way, when the compute is kept.

**The rollout history records the rollback.** `rollout undo` copies the restored revision's own cause back onto the
Deployment, so the check sets the cause after the undo. `kubectl rollout history` then shows the broken release under
its own name, followed by the rollback.

## Consequences

- A run is about 30 minutes longer.
- Locally the same functions ran against Minikube's Web BFF on 2026-12-08: the roll became ready, the broken release
  timed out and was rolled back, and the history named both.
- The rollback is of code only, as the [operations runbook](../runbooks/operations.md#roll-back-a-release) says. A
  migration that changed the schema stays, and is undone from a backup if the previous code cannot work with it.
- Kubernetes does not roll back by itself. The pipeline does, by watching the rollout. A release applied by hand is
  rolled back by hand, with the commands in the runbook.

## The first run, 2026-12-09

All 32 Deployments rolled in 3 minutes, each ready before its old pod stopped. Of the watcher's 424 requests, 4 failed,
all to Web BFF and within 6 seconds: two `502`s, then two `504`s.

APISIX's error log, kept in Log Analytics, gave the reason. It was calling the old Web BFF pod's own address,
`connect() failed (113: No route to host)` and then connect timeouts, until it logged that the address was no longer
in the list. The services' Services are headless, so gRPC callers can spread their calls across replicas. Their
names therefore resolve to pod addresses, and APISIX kept each address for the DNS record's TTL. That was longer than
the old pod's five-second pause. Telemetry ingestion, the other route to a headless Service, failed the same way. The
console, behind an ordinary Service with one stable address, never did.

So APISIX's `dns_resolver_valid` is now 2 seconds, and the pause before a pod stops is 10 seconds. A test keeps the
first well under the second.

## The second run, 2026-12-09

The pipeline's free minutes had run out after Demo, so prove, migrate and the release check ran from a workstation
against the same cluster. All 32 Deployments rolled again in 3 minutes, and 1 of the watcher's 252 requests failed: a
`504` for the operator's fleet.

APISIX did look the name up every 2 seconds, and it still called the old Web BFF pod's address 8 seconds after that pod
had stopped, and about 18 seconds after it had left the endpoints. The answer came from the cluster's DNS server,
CoreDNS, which caches each answer for up to 30 seconds on AKS. No pause short of that is safe while the gateway reaches
pods through DNS.

So **the gateway now reaches each service through an ordinary Service**: `windops-web-bff-api`,
`windops-telemetry-ingest` and `windops-sample-caller-api`, each with one stable address. A pod that starts stopping
leaves such a Service's endpoints at once, and kube-proxy sends new connections only to ready pods, with no DNS in the
way. That is why the console, behind an ordinary Service, never failed in either run. The services' certificates name
the new Services, as the gateway checks them. The headless Services stay for the gRPC callers, which spread their
calls across replicas (K8S-004) and reconnect through gRPC's own name resolution. A test keeps every gateway route on
a Service that is not headless.
