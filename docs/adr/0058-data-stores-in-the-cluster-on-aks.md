# ADR 0058: Redis, Qdrant and etcd in the cluster on AKS, their credentials in Key Vault

**Status:** Accepted, 2026-12-04, for Phase 15 step 1.

## Context

On Azure, Phase 4A deployed only the services that need nothing but Azure's own services. The rest need Redis (the
cache and rate limits), Qdrant (the knowledge index) or the gateway's etcd (APISIX's routes), which run in the cluster
locally. Each has a managed alternative: Azure Cache for Redis, Azure AI Search for vectors, and nothing for APISIX's
etcd.

The approved plan ([docs/azure-plan.md](../azure-plan.md)) already counts Qdrant's and etcd's disks in the cluster's
hourly cost, and no managed store. The cluster is deleted after every proof run, while Key Vault, in the data group,
stays.

## Decision

**They run in the cluster, from the manifests `make infra` applies locally.**
- Redis as a Deployment, Qdrant and etcd as StatefulSets on the cluster's default disks, each certificate from the
  `windops-internal` issuer, whose CA Key Vault keeps.
- Nothing about them differs from Minikube, so the local checks keep describing what runs on Azure.

**Key Vault keeps their credentials,** made the first time and read back after that:
- `windops-redis-passwords`: one password for Redis's administrator and for each service that caches, as JSON;
- `windops-qdrant-api-key`: the key Qdrant and the Knowledge Service share.

The deploy writes the Kubernetes Secrets the stores read from them, as it already does for the internal CA. Values
reach `az` on standard input, never on a command line or on disk. A service added later without a stored password stops the deploy,
which names it, rather than changing every password.

**Prove checks each store:** Redis answers PING over TLS and refuses a wrong password; Qdrant answers over TLS with
its key, verified against the internal CA, and refuses a caller without it; etcd is healthy.

## Consequences

- No new Azure resource, and no new cost beyond the two disks the plan already counts.
- What the stores hold is lost with the cluster. That is the plan for a proof run: Redis holds a cache, Qdrant's index
  is rebuilt from the documents in PostgreSQL, and the gateway's routes are loaded at every deploy.
- A live deployment that keeps its cluster would back up Qdrant as `make backup` does locally (ADR 0055), or move to
  a managed store.
- Network policy is not applied on AKS yet. The local policies allow only the cluster's own endpoints, so on AKS they
  would also block Entra, Key Vault, Service Bus and PostgreSQL. Azure's own egress rules come with the step that
  deploys every service.
