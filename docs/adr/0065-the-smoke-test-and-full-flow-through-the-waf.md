# ADR 0065: The smoke test and the full flow, run on Azure through the WAF

**Status:** Accepted, 2026-12-07, for Phase 15 step 5.

## Context

Locally, `make smoke-test` checks the platform in seconds, and `make full-flow-check` takes a fault through
detection, investigation, approval, the work and its verification to closure, counting every attempt to get round
the approval. Phase 15's exit gate asks for both on Azure, through App Gateway's WAF.

Both read four things from the local cluster that Azure does not have:

- **the public address:** a port-forward to the gateway at `https://localhost:9443`, trusting the internal CA. On
  Azure the public address is App Gateway's, and its certificate is self-signed by Key Vault until there is a domain;
- **SQL:** `psql` in the `windops-postgres-0` pod, signed in as a service. Azure's server has no such pod, and takes
  only Entra logins from inside the network;
- **the demo users' passwords:** a Kubernetes Secret. On Azure they are kept in Key Vault, as
  `windops-demo-passwords`, because the cluster is deleted after each run;
- **signals:** the local Prometheus, for fresh telemetry and firing alerts. On Azure, managed Prometheus scrapes the
  same metrics, and its rules fire Azure Monitor alerts.

## Decision

**The same two checks run on Azure, in a Flow stage after Prove,** through `make azure-smoke` and
`make azure-flow`. The deploy runs each as its own process, as it runs the demo seed (ADR 0063), with the cluster
and the public address in its environment, and what the checks read locally passed in that environment, never on a
command line:

- **The public address:** when `WINDOPS_PUBLIC_URL` is not on this machine, `keycloak_public` starts no
  port-forward, and the process trusts only App Gateway's certificate, read from Key Vault into the file
  `WINDOPS_PUBLIC_CA_FILE` names. Sign-ins, the API and the device route all go through the WAF, as a browser's and
  a turbine's would.
- **SQL in the service's own pod:** with `WINDOPS_SQL_IN_SERVICE_PODS` set, `scripts/lib/database.py` runs a check's
  statements in the owning service's pod, through `python -m windops_migrations sql`, signed in as the service, as
  the demo seed does. Locally it still uses `psql`. The command now runs several statements in one transaction, as
  `psql --command` does, because a check's clean-up lifts a table's never-change trigger, deletes its own rows and
  puts the trigger back, all or nothing.
- **The demo passwords** come from Key Vault, in `WINDOPS_DEMO_PASSWORDS`, along with Keycloak's admin password and
  the signing key.
- **Signals from Azure Monitor:** the smoke test asks managed Prometheus the same PromQL, signed in with an Entra
  token, and reads Azure Monitor's fired alerts at Sev0 or Sev1, the severity the local `critical` rules have there.
  The pipeline and the operator are given Monitoring Data Reader on the Prometheus account for this.

The smoke test now also fails when no turbine reports telemetry at all, in both places: with nothing scraped, no
series is stale, and the check would otherwise pass.

## Consequences

- Each run proves the platform end to end on Azure, through the WAF, as the exit gate needs. The Flow stage adds
  about 15 minutes, most of it the full flow's verification window.
- What the checks do is the same code in both places; only where they reach is set by the environment.
- Managed Prometheus's scrape is checked for the first time: Prove checked traces in Application Insights only.
- `keepRunning` still keeps the compute after the Flow stage, for a browser test through the WAF.
