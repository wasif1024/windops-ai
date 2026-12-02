# Independent penetration test: scope and rules of engagement

For the outside tester NCA AICG-1 calls for (M14.1b). It is written so a tester can quote, plan and start from it.
Findings go into the [findings register](findings.md), and the test is repeated after the fixes.

## The system

WindOps AI: a multi-tenant platform for investigating wind turbine faults. It uses an AI agent team that drafts
recommendations which only people approve. See the [README](../../README.md),
[architecture](../architecture.md), [security](../security.md) and [threat model](threat-model.md).

## In scope

| Target | How it is reached |
| --- | --- |
| The web console and its API, `/api/v1`, published as [OpenAPI](../api/web-bff-v1.openapi.json) | Through the gateway, over HTTPS |
| Keycloak's sign-in pages | Through the gateway, at `/auth` |
| The device ingestion route, `/ingest/v1` | Through the gateway, with a device token |
| Tenant isolation | Two demo tenants, `north-sea` and `atlas-wind`, each with an account per role |
| The agents, through investigations a user starts | Prompt injection by documents and research content; tool misuse; escalation |
| Inside the cluster (grey box, optional) | A workload's credentials, to test lateral movement and network policy |

## Out of scope

- Denial of service beyond the documented rate limits, and anything that degrades the host.
- Third-party services: Anthropic, OpenAI, LangSmith, Tavily, Open-Meteo, Azure. Testing goes only as far as what
  the platform sends them.
- Social engineering, and physical access.

## Environment

- **Where:** a dedicated deployment, never shared with real tenants. Locally that is the Minikube profile; for a
  production-like test, the Azure staging deployment from Phase 15.
- **Data:** synthetic only. Every turbine, telemetry sample and document is generated and marked synthetic
  (SIM-006).
- **Accounts:** one per role in each demo tenant, from `make demo-logins`, with MFA set up for the administrators.
- **Agents:** rehearsed by default, so tests cost nothing. Claude runs only with the owner's approval and a spend cap.

## Rules of engagement

- Testing windows, and a contact who can stop the test, are agreed in writing first.
- Stop and report at once anything critical, or any sign of real data.
- No change to another tenant's data beyond what proves the finding.
- Report each finding with steps to reproduce, its severity under CVSS v3.1, and evidence.

## What the platform already tests

`make pentest`, `make cross-tenant-check`, `make route-sweep`, `make gateway-policy-check`, `make mtls-check`,
`make agent-denial-check` and the Phase 12 prompt-injection scenarios. The tester is asked to go beyond them, not
repeat them.
