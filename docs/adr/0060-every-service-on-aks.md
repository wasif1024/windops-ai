# ADR 0060: Every service on AKS, their secrets in Key Vault, the realm seeded on every run

**Status:** Accepted, 2026-12-04, for Phase 15 step 3.

## Context

Until now the pipeline put six workloads on AKS, those that need nothing beyond Azure's own services. The rest need
what steps 1 and 2 brought (Redis, Qdrant, Keycloak) and a few values that exist only locally:

- each caching service's Redis login;
- the Identity Service's Keycloak client secrets, which `make identity-seed` makes when it seeds the realm;
- Secrets mounted as files rather than read as variables: the agent token key, Qdrant's key for the Knowledge Service,
  and the provider keys (Claude, OpenAI, Tavily, LangSmith).

The cluster is deleted after every run; Key Vault, in the data group, stays.

## Decision

**Every workload of the azure overlay runs, except the gateway, the console and the simulator,** which come with the
public address in step 4 (ADR 0062 brings the gateway and console; the simulator comes in step 5). The list comes from the overlay, so a new service joins it without a change here. Each image
is found as `make images` finds it, and they build four at a time to keep the platform job inside its hour.

**Values with no other source are made once and kept in Key Vault:**
- Redis logins are made from the passwords Key Vault keeps (ADR 0058), as `make secrets` makes them locally, and
  written for the SecretProviderClasses to read.
- The agent token key is an ECDSA P-256 key made once, so tokens stay verifiable across runs.
- The demo users' passwords are made once, so a demo login is the same from run to run.

**The realm is seeded on every run,** by the local seed, in a process of its own whose settings name the AKS cluster
and the gateway's public address. Its clients' redirect addresses and token issuer are that address. The Identity
Service's client secrets are written to Key Vault before the services start, so its SecretProviderClass finds them.

**Provider keys are optional.** A key put in Key Vault under its local Secret's name is mounted where it is used, as
locally; without one, that feature waits, and investigations run rehearsed. They are added in step 5, with the project
owner's agreement, since they are the owner's own accounts.

## Consequences

- Prove now checks every service is available, every database's migrations ran, no Workload ID pod has a password,
  and the realm names the public address as its issuer.
- Network policy still waits for its own step: Azure's egress rules for Entra, Key Vault, Service Bus, PostgreSQL and
  Azure Monitor differ from the local ones.
- Everything requests about 0.9 CPU and 4.1 GiB, which fits one user node; the autoscaler adds the second if needed.
