# ADR 0063: The demo seeded on AKS, with the simulator

**Status:** Accepted, 2026-12-05, for Phase 15 step 5.

## Context

Steps 1 to 4 put every workload but the simulator on AKS, behind the WAF. Locally, `make seed-demo` gives a running
platform its demo: roles, tenants, wind farms, a device credential for each turbine, the synthetic documents, and in
each demo tenant a recorded fault that the detector finds and the agents investigate, rehearsed, until the case waits
for review (M14.5). The simulator is ready only once its turbines have device credentials.

Most of the seed already runs against any cluster: each part runs inside a service's pod, or calls a service over
mutual TLS through a port-forward with a certificate from the `windops-internal` issuer. Two statements did not: the
seed read a case's status and held the detector off a turbine by signing in at the PostgreSQL pod. Azure has no such
pod, and its server is reachable only from inside the network, with Entra logins.

The owner chose which providers the demo on Azure reaches: OpenAI's embeddings, Tavily's web research and LangSmith's
traces, not Claude, whose spend waits for the one paid run after every phase.

## Decision

**A Demo stage, between Platform and Prove, runs the same seed against AKS,** in a process whose settings name the
cluster and the public address, as the realm seed does. It has its own hour, as the seed waits for each tenant's case
to be found and investigated. Then it restarts the simulator and waits for it. The Platform stage deploys the
simulator with every other workload, but does not wait for it.

**The seed's SQL runs in the owning service's pod, as that service:** `python -m windops_migrations sql --tenant`,
with the statement on standard input. The service's own login works in both places, a password locally and Entra on
Azure, so the seed has one path. Row-level security stays on: the statement runs in the tenant named, or across every
tenant only with `--all-tenants`. It runs one statement, in a transaction.

**Two secrets the seed reads locally come from Key Vault on Azure:** Keycloak's admin password, from `make secrets`'
file, and the internal identity signing key, from its Kubernetes Secret. On Azure both are only in Key Vault, mounted
into the pods that use them. The Demo stage reads them there and passes them in the seed's environment, never on a
command line: `WINDOPS_KEYCLOAK_ADMIN_PASSWORD` and `WINDOPS_INTERNAL_SIGNING_KEY`. With neither set, the seed reads
them as before. The first run stopped here, at the demo users' roles.

**A breaker's window rolls in time too, and the seed waits out a service still settling.** The second run stopped at
the first call that needed Telemetry to ask Asset about a turbine. As the services started, the Evaluation Service
had called Asset while Authorization was not yet reachable: nine failed checks, below the breaker's minimum of ten
calls, so it stayed closed. Five minutes later the seed's first call succeeded, was the tenth, and nine of ten had
failed: the breaker opened on a success, for 30 seconds, and refused the seed's next call. A call's result now counts
for 60 seconds (`window_seconds`), within the SRS's rolling 20 calls. The seed also tries an unavailable call again,
for up to two minutes, as a client of services just deployed should.

**Provider keys go into Key Vault only by name:** `make azure-keys KEYS="OPENAI_API_KEY TAVILY_API_KEY
LANGSMITH_API_KEY"` reads them from `.env` and stores them through standard input, under the local Secret's name. The
deploy already mounts any it finds, only in the pod that uses it. With no Anthropic key, investigations run
rehearsed, as `WINDOPS_INVESTIGATION_AGENTS=rehearse` sets, and the seed never runs any other kind.

## Consequences

- A pipeline run now ends with a demo a person can sign in to, when it is kept running.
- The run takes longer: the Demo stage adds the seed, about the time `make seed-demo` takes locally.
- The SQL command gives anyone who may exec into a service's pod the service's own data, which they had already:
  the pod holds the login. It adds no new access.
- Keys stay in Key Vault after the compute goes, and cost nothing there. Removing one is `az keyvault secret delete`.
