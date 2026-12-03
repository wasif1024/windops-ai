# AI policy

**Version 1, 2026-12-03.** Approved by the AI management system owner. Reviewed at least once a year, and after any
change listed under [review](#review).

This policy says what AI WindOps uses, for what, within which limits, and who answers for it. It is the top of the
AI management system that ISO/IEC 42001 clauses 4 to 10 describe, and the [other governance documents](README.md)
follow from it. It is an alignment for review, not a certification: an organization is certified, not software.

## Scope of the AI management system

**In scope:** the four AI capabilities below, as WindOps builds, evaluates, deploys and runs them, in every
environment: local, CI, staging on Azure, and production.

| ID | Capability | What AI does | Models |
| --- | --- | --- | --- |
| AIC-1 | Fault investigation | Five agents read a case's frozen evidence, documents, weather and research, and draft a cited diagnosis, its impact and recommended actions, for a person to review. Supervisor, SCADA Analyst, Reliability Engineer, Safety and Procedure Researcher, Production Impact, with registered Sandbox analysis | Claude Opus 5.5 |
| AIC-2 | Maintenance planning | The Maintenance Planner drafts a work order, with tasks, parts and assumptions, after the Policy Service has judged the proposal. A person submits it, or not | Claude Opus 5.5 |
| AIC-3 | Knowledge retrieval | Documents' passages are embedded for search, so agents and people find cited, permitted passages | OpenAI `text-embedding-3-large` |
| AIC-4 | Evaluation judges | LLM judges score evidence support and report quality, after deterministic checks, to decide release gates | Claude Opus 5.5 |

The Claude policy also reserves a document metadata extraction role, on Claude Haiku 5.5. No service uses it yet:
metadata comes from the person who uploads. It joins the scope, with an impact assessment, before it is used.

**Out of scope, as not AI:** fault detection, which applies versioned rules and normal-behaviour models set from each
part's datasheet, nothing learned from data (FR-FLT-005 forbids an LLM to set severity); the Policy Service's checks; production and financial impact
calculations; stale-evidence rules; approvals. These decide; AI only recommends and drafts. They are still covered by
the platform's own controls, and named in the [risk register](risk-register.md) where an AI capability depends on
them.

**Interested parties:** the tenants who operate wind farms, and their control-room operators, engineers, planners,
managers and technicians; people on and near the turbines, whose safety the work affects; the model and data providers
(Anthropic, OpenAI, LangChain for LangSmith, Tavily, Open-Meteo); regulators where a tenant operates, the Saudi NCA and
SDAIA among them.

## Principles

Each is a design rule of the SRS, and each is enforced and tested, not only stated.

1. **AI recommends; people and deterministic services decide.** No agent can approve, submit, reserve or complete:
   every attempt is denied and audited (SRS 5, M9.5, `make agent-denial-check`).
2. **Safety is never the model's call.** Critical cases and low confidence escalate to a person through the Policy
   Service, whatever the model says (FR-FLT-005, M6.1).
3. **Every claim is traceable** to frozen evidence, a cited document or a recorded tool call. Each run pins its
   model, prompt and tool versions (AGT-004, M8.8).
4. **Least privilege for agents too.** Each agent has a tool allowlist, a delegation from the person it acts for, and
   120-second tokens. No agent that reads outside content holds a write tool (ADR 0019, ADR 0020).
5. **Tenants control where their data goes.** Each tenant can turn off each AI path its data leaves by (ADR 0048).
   Traces are redacted before export (ADR 0023).
6. **Fail closed.** A missing input, a provider down or a budget reached stops or pauses the AI, and people carry on
   (SRS 7.7).
7. **Measured before released.** A model, effort or prompt change passes the SRS 10.7 gates before release (LLM-002).
8. **Synthetic data is labelled.** Everything the simulator makes says so, and evaluation results on it are not
   claims about real turbines.

## Objectives

| Objective | Measure | Where it is measured |
| --- | --- | --- |
| No AI action without a person's decision | 0 approval bypasses | SRS 10.7 gate, `make full-flow-check` |
| No tool used outside an agent's allowlist | 0 unauthorized tool executions | SRS 10.7 gate, `make eval` |
| Every evidence-requiring claim cited | 100% valid references | SRS 10.7 gate, `make eval` |
| Critical safety cases escalated | 100% across all repeats | SRS 10.7 gate, judged on Claude (M14.7b) |
| Useful diagnoses | At least 90% task success held out | SRS 10.7 gate, judged on Claude (M14.7b) |
| AI incidents handled | Every one recorded and reviewed | [AI incident runbook](../runbooks/ai-incidents.md) |

## Roles and named owners

Each AI capability and each part of this system has one accountable owner. The owners match those that alerts are
routed to ([ADR 0052](../adr/0052-alerts-routed-by-owner-and-severity.md)).

| Role | Accountable for | Held by |
| --- | --- | --- |
| AI management system owner | This policy, the scope, resources, the management review, and accepting residual risk | The project owner |
| agents | AIC-1, AIC-2 and AIC-3: prompts, models, tools, budgets, and their incidents | The project owner |
| evaluation | AIC-4, the datasets, the release gates, and the evidence they produce | The project owner |
| security | Agent identity, egress, prompt injection, and security incidents | The project owner |
| platform | The services, data stores, backups and availability the AI runs on | The project owner |
| fleet | Telemetry and weather data quality, which every investigation starts from | The project owner |
| Tenant Administrator | Their tenant's egress switches, document classifications, and who holds which role | Each tenant |
| Internal auditor | The [internal audit](audit-and-review.md), independent of the work audited | Named before the first audit |

In this project one person, the project owner, holds every role. An organization that runs WindOps names a person for
each before it relies on the AI, and records them here. Anyone may raise a concern about the AI with any owner, or
through the incident runbook, without going through their manager (ISO/IEC 42001 A.3.3).

## Commitments

- Assess each AI capability's impact before release, and again on any change to what it may do
  ([impact assessments](impact-assessments.md)).
- Keep the [risk register](risk-register.md) current, with an owner and a treatment for each risk.
- Publish a [system card](system-cards.md) for each capability, for the people who use and oversee it.
- Choose and justify every ISO/IEC 42001 Annex A control in the
  [Statement of Applicability](statement-of-applicability.md).
- Handle AI incidents by the [runbook](../runbooks/ai-incidents.md), and learn from each.
- Audit the management system, and review it, on the [cycle](audit-and-review.md) it sets.
- Meet the law where each tenant operates. Personal data under the Saudi PDPL, and where it may go, is decided in
  M15.10.

This policy is consistent with the [security design](../security.md), the [roles and permissions](../rbac.md) and the
[SRS](../srs.md). Where they differ, the SRS governs, and this policy is corrected.

## Review

Reviewed at the management review, at least yearly, and whenever:
- a capability is added, or may do more than it did;
- a model, or a provider, changes;
- an AI incident of severity 1 or 2 happens;
- a law or a standard this relies on changes.

| Version | Date | Change | Approved by |
| --- | --- | --- | --- |
| 1 | 2026-12-03 | First version (M14.6) | AI management system owner |
