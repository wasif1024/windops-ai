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

### The first run: the WAF's SQL rules and Keycloak's tokens

On the first run every other step passed, but the first demo operator's sign-in was refused, with no
trace: the login page loaded, and the form's post was not answered by Keycloak. The page is the one
request without cookies. The post carries Keycloak's session cookies, long random base64url, and the
default rule set's SQL rules read those as SQL: rule 942440 takes `--` followed later by `-` as a
comment, which random base64url of a cookie's length holds 8 to 30% of the time, and rule 942430
counts twelve hyphens as too many special characters, as in every authorization code, which joins
three UUIDs. Browsers would have been refused at random too, and so would token refreshes.

Keycloak only compares these values, signed, and never puts them into SQL. So the WAF policy now
excludes them from the `SQLI` rule group alone, by name: cookies starting `KC_`, `KEYCLOAK_` and
`AUTH_SESSION_ID`, and the arguments `session_code`, `execution`, `tab_id`, `client_data`, the
password fields Keycloak hashes, `code`, `code_verifier`, `refresh_token`, `subject_token` and
`id_token_hint`. Every other rule still reads them, the policy stays in Prevention, and the rest of
each request is still read by the SQL rules.

App Gateway now sends its firewall log to the Log Analytics workspace (`AGWFirewallLogs`), so a
refusal names its rule. And the checks' login now says how the form was answered when Keycloak did
not answer it: a refused password is still `None`, a 403 or 429 is an error with its status.

## Consequences

- Each run proves the platform end to end on Azure, through the WAF, as the exit gate needs. The Flow stage adds
  about 15 minutes, most of it the full flow's verification window.
- What the checks do is the same code in both places; only where they reach is set by the environment.
- Managed Prometheus's scrape is checked for the first time: Prove checked traces in Application Insights only.
- The WAF skips the SQL rules for Keycloak's own token names only. A value smuggled in one of those
  names reaches Keycloak, which compares it with what it signed, and nothing else.
- The firewall log costs a little Log Analytics ingestion, within the workspace's daily cap.
- `keepRunning` still keeps the compute after the Flow stage, for a browser test through the WAF.
