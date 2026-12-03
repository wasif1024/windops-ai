# Deployment

The system runs on Kubernetes, with Minikube as the local target. Set up the local cluster using
[infrastructure/minikube](../infrastructure/minikube/README.md).

## Bootstrap

SRS 11.4 defines this order:

```bash
make cluster          # start the cluster and its image registry
make images           # build every image, then push and sign it in the cluster's registry
make secrets          # create namespaces and local secrets, with the signing key's public half
make infra            # create network policies, signature checks, cert-manager, etcd, data stores, Keycloak and observability
make identity-seed    # create the Keycloak realm, tenants and demo users
make migrate          # run each service's migration Job
make services         # deploy the gateway and services
make gateway-routes   # apply the gateway's routes
make seed-demo        # roles, tenants, assets, devices, documents, and a fault case in each demo tenant
make smoke-test       # health, a real login, gRPC, the demo cases, live data and alerts, in seconds
```

`make seed-demo` is safe to repeat. Besides the seeds `make dev` runs, it adds the synthetic documents, and in each
demo tenant a turbine of its own that replays a recorded fault: gearbox oil overheating in `north-sea`, bearing wear in
`atlas-wind`. The tenant's own default rules find it, the detector opens the case, and its investigation runs,
rehearsed, until it waits for a person's review. That turbine's device is then revoked, as no live data will come from
it. It needs `WINDOPS_INVESTIGATION_AGENTS=rehearse`, so it never pays for Claude.

`make smoke-test` changes nothing. Run it after any deployment; it takes seconds.

Each namespace denies all traffic by default, and each workload may make only the calls
its code makes (ADR 0047). Only images `make images` signed may run in the windops namespaces, and it rolls
out each workload whose image changed, so a rebuild needs no restart (ADR 0054). After a service starts calling another, run `make network-policies`,
which regenerates the policies, and a test fails until you do. `make help` lists what each one does, and which module delivers it.

## Check it

| Command | What it proves |
| --- | --- |
| `make scaffold-check` | The service template builds, runs and shuts down cleanly |
| `make smoke-test` | Every workload ready, each demo operator signs in through the gateway, Web BFF answers over gRPC, each demo case waits for review and stays in its tenant, the fleet's telemetry is fresh, and nothing critical fires |
| `make runbooks-check` | Every alert links its runbook, and every runbook's read-only Check commands run ([runbooks](runbooks/README.md)) |
| `make connections-check` | Each PostgreSQL login is held to its share of connections, one at its share is refused alone, and the shares fit ([ADR 0056](adr/0056-a-connection-budget-for-postgresql.md)) |
| `make backup-check` | Backups are taken nightly, copied off the node, restore identically, refuse damage, and a real restore brings the data back ([backup and restore](backup-and-restore.md)) |
| `make signing-check` | Only signed images start in the windops namespaces; unsigned, wrongly signed, replaced and outside ones are refused |
| `make cluster-check` | Manifests, Pod Security, default-deny with a Cilium allow, and graceful shutdown work on the cluster |
| `make gateway-check` | The gateway routes, skips unhealthy backends, and keeps routes through restarts |
| `make observability-check` | One call appears in logs, traces and metrics, and dashboards work |
| `make sample-check` | Two services work together, through the gateway |
| `make autoscaling-check` | gRPC calls spread across replicas, and an autoscaler adds one under load |
| `make load-test` | Measures telemetry, investigations, gateway limits and scaling, and records them in docs/load-tests |
| `make capacity` | Measures each workload's steady CPU and memory, for the capacity record in docs/capacity |
| `make alerts-check` | Every SRS 10.3 alert is loaded, and routed by severity and owner, end to end |
| `make postgres-check` | Services are isolated in PostgreSQL, and data survives a restart and a restore |
| `make redis-check` | Services are isolated in Redis, nothing survives a restart, and an outage is handled safely |
| `make qdrant-check` | Qdrant needs a key, and vectors survive a restart and a restore |
| `make nats-check` | Events survive a restart, only a subject's owner can publish it, failures reach the dead-letter stream, and an outage is reported |
| `make migrate-check` | Migration Jobs apply once, repeat safely, undo a failure, and cannot collide |
| `make outbox-check` | A state change and its event commit together, wait out a JetStream outage, and are not stored twice |
| `make audit-check` | A repeated event makes one record, records cannot change, tampering is detected, and outages lose nothing |
| `make events-check` | Real failures appear on the Events dashboard, and their alerts fire |
| `make identity-check` | Keycloak signs in through OIDC, issues the tenant claim, and enforces its rules |
| `make mfa-check` | Administrators must use a second factor, step-up works, and recovery codes work. Takes about 7 minutes |
| `make edge-check` | The gateway serves only HTTPS, and exposes only Keycloak's sign-in pages |
| `make gateway-policy-check` | The gateway refuses missing, forged and tenantless tokens, enforces CORS, and limits sign-ins |
| `make frontend-check` | A real browser signs in through the gateway, and sees the branded, role-aware shell |
| `make token-exchange-check` | A user's token becomes a 2-minute one for the agent runtime only, and only its owner can exchange it |
| `make mcp-servers-check` | The Documentation, Tavily, Weather, Filesystem and PostgreSQL MCP servers answer only a cluster certificate and a token for them, return cited and wrapped results from the real services, count limits in Redis and audit every call |
| `make mcp-check` | A token for an MCP server carries only the tools asked for, and the MCP foundation refuses any other token, checks schemas and limits, audits each call and wraps external text |
| `make bff-check` | Real logins reach Web BFF through the gateway, bad tokens are refused, and limits fail closed |
| `make cross-tenant-check` | Every tenant table forces row-level security, and every API refuses another tenant's data (DAT-008) |
| `make tenant-check` | Tenants, branding and row-level security keep each tenant's data to itself |
| `make identity-service-check` | Users are created, disabled and signed out in their own tenant only, and refused when Authorization is down |
| `make authorization-check` | Roles, scoped grants, step-up, break-glass and audited denials work |
| `make data-tls-check` | Each data store refuses plain connections, and loads a renewed certificate with no restart |
| `make mtls-check` | Only services with a certificate from our CA can connect, and a renewed certificate is picked up |
| `make phase-1-gate` | A call is traced through the gateway, and its breaker opens under a fault |
| `make phase-2-gate` | An event survives a pod restart, and a redelivered audit event creates only one record |
| `make citation-check` | Through the MCP servers, every result carries its citation or provenance, and other tenants', other wind farms' and role-less users get nothing |
| `make phase-7-gate` | `citation-check` with every Phase 7 check and the earlier ones Phase 7 touched: 14 in all |

## Data

[PostgreSQL](../infrastructure/data/postgres/README.md) describes the service databases, and how to
reset, back up and restore them.

[Redis](../infrastructure/data/redis/README.md) describes the cache, and what happens when it is down.

[Qdrant](../infrastructure/data/qdrant/README.md) describes vector storage, and how to reset, back up and
restore it.

[Keycloak](../infrastructure/security/keycloak/README.md) describes login, tenants and token rules.

[NATS JetStream](../infrastructure/data/nats/README.md) describes the event streams, who can publish them,
and what happens when it is down.

## Environments

| Overlay | Used for | Replicas |
| --- | --- | --- |
| `local` | A 16 GB laptop | 1 |
| `ci` | Automated checks | 1 |
| `production-example` | An example for a larger cluster, not a tested deployment | 2 |

Set `OVERLAY` to choose one, as in `make services OVERLAY=ci`.

## Limits

- CI renders the manifests, but has no cluster. The checks above run locally.
- The project is a portfolio-grade platform on synthetic data, and is not certified for production use
  (SRS 1).
