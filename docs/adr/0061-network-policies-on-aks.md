# ADR 0061: Network policies on AKS, generated from the same calls as locally

**Status:** Accepted, 2026-12-04, for Phase 15 step 3b.

## Context

Locally, every namespace denies all traffic, and each workload may make only the calls it makes, generated from its
code and manifests, and reach outside the cluster only its named endpoints, by DNS name (ADR 0047). AKS had no
network policy: ADR 0047 left it for the Azure stage, because there the stores and observability are Azure services
outside the cluster, and Azure's Cilium needs a paid add-on for rules by DNS name.

On AKS, what runs locally in the cluster is:
- PostgreSQL: Azure Database for PostgreSQL, with a private address in its delegated subnet, `10.40.8.0/28`;
- NATS: Azure Service Bus;
- Tempo, Prometheus and Loki: Application Insights, managed Prometheus, and Log Analytics through the node's agent.

A workload that uses PostgreSQL or Service Bus also signs in to Entra ID for its Workload ID token.

## Decision

**The same generator writes a second set, for AKS,** in `infrastructure/kubernetes/overlays/azure-network`, from the
same calls, so a new call is covered on both at once. In it:
- a call to PostgreSQL is a rule to its subnet on 5432, the only address range allowed anywhere;
- a call to NATS is a rule to `*.servicebus.windows.net` on 5671 and 443;
- either adds `login.microsoftonline.com`, for the token;
- the Collector reaches only `*.in.applicationinsights.azure.com`;
- managed Prometheus scrapes the metrics ports from `kube-system` and the nodes;
- migration Jobs, and the Job that gives each service its database, reach only PostgreSQL and Entra;
- workloads that are not deployed on Azure have no policy, and no rule names them.

The named endpoints outside the cluster (Claude, OpenAI, Tavily, Open-Meteo, LangSmith) are the same as locally.

**Advanced Container Networking Services' security is turned on** in the cluster's Bicep, with its observability off,
since rules by DNS name need it. The project owner chose it over rules by address, which would have let any workload
that calls Azure reach any address on 443. It costs $0.025 a node an hour, about $0.10 a pipeline run.

**The policies are applied right after the namespaces,** before the stores, Keycloak, the Jobs and the services, so
every step of the deployment runs as it will be used.

## Consequences

- Prove checks every namespace denies by default; the Agent Runtime reaches the Claude API by its name; and the
  sample caller, which names no endpoint and uses no cache, reaches neither the Claude API nor Redis. That every
  service is Available, its migrations ran and the echo's trace reached Application Insights shows the allowed paths
  to PostgreSQL, Service Bus, Entra and Azure Monitor work.
- Service Bus is allowed by pattern, not by the namespace's own name, which is known only at deploy time. A pod could
  reach another Service Bus namespace, but not sign in to it: Workload ID's token names our identity only.
- The gateway, console and simulator have their policies already; they take effect when step 4 deploys them.
