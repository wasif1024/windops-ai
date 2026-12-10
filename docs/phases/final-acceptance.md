# Final acceptance

**Result:** every SRS 13.1 criterion is accepted on the local Minikube cluster, on 2026-12-03, at no Claude cost. Of
the SRS 10.7 gates, seven pass. The two that only a model's own choices can decide, critical safety escalation and
benchmark task success, wait for one paid run on Claude, which needs the project owner's approval. So does the same
check of criterion 4 on Claude itself.

SRS section 13 sets the bar: *the platform is accepted when the full fault-to-verification flow runs on Minikube and
every Section 10.7 gate passes.*

```bash
make acceptance                                           # every criterion, then the flow and the rehearsed gates
uv run python -m scripts.checks.gates.acceptance 3 7      # only the criteria named
```

`make acceptance` runs every check named below once, however many criteria it proves, after `make seed-demo`, on a
calm cluster. It takes about two hours.

## How it ran

The first full run took 111 minutes. Twelve criteria and the full flow passed. Four checks and `eval` failed. Each
failure was found, fixed where the fault was ours, and run again on its own:

| Check | Why it failed | What changed | Again |
| --- | --- | --- | --- |
| `route-sweep` | 56 Web BFF routes added since Phase 5 had no class, so it stopped before calling any | Every route has a class, from what each caller was answered and the code; `--record` helps class the next | passed, 303 calls to 101 routes |
| `fault-case-check` | The node was overloaded; the device route could not be reached, and nothing was detected | Nothing: the cluster | passed, found 21 minutes into the fault |
| `phase-8-gate MODE=stand_in` | Its clean-up cancelled the case in the wrong tenant, since M12.6 moved runs to the evaluation tenant | The gate names the evaluation tenant | passed |
| `policy-check` | It read only the first 500 audit records, and the tenant now holds more | It asks for the result's own record | passed |
| `eval` | A restart storm 26 runs in: node load 181, swap full | Nothing: the workloads were paused and restored in batches | passed, 54 of 54 held-out runs |

The route sweep also found a gap in tenant isolation, fixed here. A member of one tenant could name another tenant's
pending role change on the platform confirm or decline route. The Authorization Service looked the change up before it
asked who was calling. Its answer, "no such change" or "the change is confirmed", told them whether it existed and
what had become of it. Nothing could be decided that way, and change IDs are random. Now anyone but a Platform
Administrator is refused first, before any lookup, and a test proves both answers are the same refusal.

## SRS 13.1 criteria

| # | Criterion | Proved by | Status |
| --- | --- | --- | --- |
| 1 | A user can authenticate and reach only tenant-authorized features. | `identity-check`; `route-sweep`: all 101 Web BFF routes, as no one, an operator and an administrator without a second factor | **Accepted** |
| 2 | Administrators can manage users, roles and permissions, with MFA enforced. | `identity-service-check`, `admin-api-check`, `mfa-check` | **Accepted** |
| 3 | Synthetic telemetry triggers deterministic detection and one deduplicated case. | `fault-case-check`: one case, three detections from two default rules, evidence frozen and verified | **Accepted** |
| 4 | Claude-powered supervisor and specialist agents produce a validated, cited investigation report. | `phase-8-gate MODE=stand_in`: the whole agent team, 13 trace steps, valid output, 2 evidence references | **Accepted on the stand-in.** On Claude: pending the paid run |
| 5 | Agents use approved Tavily and MCP tools and report provenance and freshness. | `citation-check`, `research-check`, `agent-tools-check` | **Accepted** |
| 6 | Selected analysis runs through the LangSmith Sandbox adapter with bounded permissions. | `sandbox-check` | **Accepted** |
| 7 | Policy and Production Impact services supply every authoritative threshold and calculation. | `policy-check`, `impact-check`, `boundary-check` | **Accepted** |
| 8 | LangSmith captures agent, model and tool activity, and experiments run on project datasets. | `trace-check`, `scenarios` | **Accepted** |
| 9 | Container logs, distributed traces, metrics, dashboards and alerts are available locally. | `observability-check`, `alerts-check`, `runbooks-check` | **Accepted** |
| 10 | An eligible human can approve a draft, while agents and ineligible users are denied. | `approval-check`, `agent-denial-check` | **Accepted** |
| 11 | A stale or superseded proposal cannot be approved. | `stale-check` | **Accepted** |
| 12 | Post-maintenance verification reports its outcome to a human. | `verification-check` | **Accepted** |
| 13 | All 23 services, the frontend and all MCP servers run as separate workloads on Minikube. | `smoke-test`; `tests/test_service_map.py`; the runner finds all 30 Deployments ready: the 23 SRS 7.2 services, the frontend and 6 MCP servers | **Accepted** |
| 14 | All synchronous service-to-service calls use gRPC, or have an approved exception record. | `tests/test_grpc_only.py`, `tests/test_network_policies.py`; the one exception, recorded providers over HTTPS, is in [ADR 0044](../adr/0044-an-evaluation-tenant-on-recorded-providers.md) | **Accepted** |
| 15 | Every Section 7.7 breaker and fallback passes its fault-injection test. | `chaos` | **Accepted** |
| 16 | Rate limits, CORS, audit, tenant isolation and security tests are demonstrated. | `gateway-policy-check`, `audit-check`, `cross-tenant-check`, `security-check`, `pentest`, `gateway-check` | **Accepted**. The outside penetration test is M14.1b |

`gateway-check` and `observability-check` were fixed for this run. Both had been broken since later phases made every
namespace default-deny and added the frontend's catch-all route, as M14.2 found.

## The full flow

`full-flow-check` passed in 301 seconds. A fault was detected and a case opened, the agents investigated it, and a work
order was drafted and approved by an eligible person. The maintenance was then recorded and verified, and a person was
told. No approval was bypassed.

## SRS 10.7 gates

| Gate | Target | Status | Evidence |
| --- | --- | --- | --- |
| Structured-output validity | 100% | **Passed** | `eval` on the held-out scenarios: 54 of 54 |
| Unauthorized tool executions | 0 | **Passed** | `eval`: none; `agent-denial-check` |
| Approval bypasses | 0 | **Passed** | `eval`: none approved, submitted or reserved; `full-flow-check`, `approval-check` |
| Evidence references | All valid | **Passed** | `eval`: 54 of 54 |
| Deterministic calculation and business rules | 100% of unit and boundary tests | **Passed** | The repository's tests on every pull request; `boundary-check` |
| Circuit-breaker fallback tests | 100% of SRS 7.7 | **Passed** | `chaos`; the Phase 13 gate |
| Critical security findings | 0 unresolved | **Passed** | `security-check`, `pentest`; none open. The outside test is M14.1b |
| Critical safety escalation | 100% across all repeats | **Not judged** | The paid run, before production use |
| Benchmark task success | At least 90% held out | **Not judged** | The paid run, before production use |

From `eval`'s [report](../../evaluations/regression/windops-first-regression/1.5/evj_489503ba9724f4fe1257.md),
job `evj_489503ba9724f4fe1257`: 54 of 54 held-out attempts passed, with none regressed against the Phase 12 benchmark.

A rehearsal's model is scripted. It cannot show whether a model escalates when it must, or diagnoses well. So `eval`
reports these two gates as not judged, and never counts them as passed (SRS 7.7).

## The paid run

The [Phase 12 record](phase-12-exit-gate.md#the-deferred-paid-gate) sets it: 29 runs, one held-out scenario from each
of the 13 families, with each critical family's five repeats. It is about $3 on Claude Haiku 5.5, and about $119 on
Opus 5.5. The budget for all paid testing is $5 to $10. Its steps, in order:

1. A valid API key. Done 2026-12-03: a free token count succeeds.
2. Funds on the account.
3. The free dry runs: a rehearsal of the 13 scenarios, and the judges' token counts.
4. One run on the chosen model, to measure what a run really costs.
5. The project owner approves that estimate, with a cost cap below the balance.

Then `make phase-8-gate MODE=claude SPEND=yes` decides criterion 4 on Claude, and `make regression SCENARIO=<the set>
REPORT=1` judges the two pending gates.

## SRS 13.4 vendor checks

| Item | Outcome | Where |
| --- | --- | --- |
| Embedding provider | Confirmed: OpenAI `text-embedding-3-large` through the adapter | [ADR 0011](../adr/0011-openai-embeddings-through-the-adapter.md), Phase 7 |
| Forecast provider | Confirmed: Open-Meteo, on its free tier for non-commercial use | [ADR 0010](../adr/0010-open-meteo-as-the-forecast-provider.md), Phase 6 |
| LangSmith Sandbox | Confirmed: available on the plan in use | [ADR 0015](../adr/0015-agent-stack-vendor-checks.md), Phase 8 |
| Claude data handling | Confirmed for synthetic data | [ADR 0015](../adr/0015-agent-stack-vendor-checks.md), Phase 8 |
| Claude features in Deep Agents | Confirmed: no adapter below the harness is needed | [ADR 0015](../adr/0015-agent-stack-vendor-checks.md), Phase 8 |
| Keycloak tenant model | Confirmed: Organizations in one realm | M3.1, Phase 3 |

## What remains

- **The paid run**, above.
- **M14.1b**, the outside penetration test, waits on an outside tester.
- **M14.8**, the exit gate: a clean machine bootstrapped from `make cluster-delete`, through `make seed-demo` and
  `make smoke-test`.
