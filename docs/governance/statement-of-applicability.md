# Statement of Applicability

**Version 1, 2026-12-03.** For the AI management system in the [AI policy](ai-policy.md), as ISO/IEC 42001 clause
6.1.3 asks: every control of Annex A, whether it applies, why, how WindOps meets it, and the evidence.

The control titles are paraphrased, not quoted: the standard's text is licensed. Check them against a licensed copy
before an audit ([AI governance](../ai-governance.md#the-sources)).

**Status:** *implemented* means built and proven by the evidence named; *partly* means built, with a named part still
to come; *planned* means a named module delivers it. Every control applies. A.5.4 applies only in part, as recorded.

## A.2 Policies related to AI

| Control | Title | Applies | Why, and how WindOps meets it | Status | Evidence |
| --- | --- | --- | --- | --- | --- |
| A.2.2 | AI policy | Yes | A documented AI policy, its scope and principles | Implemented | [AI policy](ai-policy.md) |
| A.2.3 | Alignment with other policies | Yes | The policy defers to the SRS, the security design and the roles and permissions | Implemented | [AI policy](ai-policy.md#commitments) |
| A.2.4 | Review of the AI policy | Yes | Reviewed yearly and on named triggers, with a change log | Implemented | [AI policy](ai-policy.md#review), [audit and review](audit-and-review.md) |

## A.3 Internal organization

| Control | Title | Applies | Why, and how WindOps meets it | Status | Evidence |
| --- | --- | --- | --- | --- | --- |
| A.3.2 | AI roles and responsibilities | Yes | An accountable owner for each capability and area, matching alert routing | Implemented | [AI policy](ai-policy.md#roles-and-named-owners), [ADR 0052](../adr/0052-alerts-routed-by-owner-and-severity.md) |
| A.3.3 | Reporting of concerns | Yes | Anyone may raise a concern with any owner, or as an AI incident | Implemented | [AI incident runbook](../runbooks/ai-incidents.md) |

## A.4 Resources for AI systems

| Control | Title | Applies | Why, and how WindOps meets it | Status | Evidence |
| --- | --- | --- | --- | --- | --- |
| A.4.2 | Resource documentation | Yes | Models, providers, tools, data and compute documented per capability | Implemented | [System cards](system-cards.md), [microservices](../microservices.md) |
| A.4.3 | Data resources | Yes | Telemetry, documents and evaluation datasets, with provenance and versions | Implemented | [Evaluation strategy](../evaluation-strategy.md), `make scenarios` |
| A.4.4 | Tooling resources | Yes | Each agent's tools are allowlisted; Sandbox tasks are registered and limited | Implemented | [ADR 0020](../adr/0020-windops-mcp-and-agent-allowlists.md), [ADR 0024](../adr/0024-registered-tasks-in-langsmith-sandbox.md), `make agent-tools-check` |
| A.4.5 | System and computing resources | Yes | Capacity measured and sized; budgets bound model use | Implemented | [Capacity](../capacity/README.md), [ADR 0017](../adr/0017-the-claude-policy-as-versioned-configuration.md) |
| A.4.6 | Human resources | Yes | Roles held and competence: approvers and reviewers read the system cards before use | Partly: an operating organization names its people and trains them | [AI policy](ai-policy.md#roles-and-named-owners), [system cards](system-cards.md) |

## A.5 Assessing impacts of AI systems

| Control | Title | Applies | Why, and how WindOps meets it | Status | Evidence |
| --- | --- | --- | --- | --- | --- |
| A.5.2 | Impact assessment process | Yes | Each capability assessed before release and on named triggers | Implemented | [Impact assessments](impact-assessments.md#review-triggers) |
| A.5.3 | Documentation of impact assessments | Yes | Kept, versioned, in the repository | Implemented | [Impact assessments](impact-assessments.md) |
| A.5.4 | Impact on individuals and groups | Yes, in part | The AI makes no decision about people: it concerns turbines, and every decision records the rules it used. Fairness between groups of people does not arise, so it is limited to safety and privacy, which are assessed | Implemented | [Impact assessments](impact-assessments.md) |
| A.5.5 | Societal impacts | Yes | Effects on safety, renewable output and the tenant's business assessed per capability | Implemented | [Impact assessments](impact-assessments.md) |

## A.6 AI system life cycle

| Control | Title | Applies | Why, and how WindOps meets it | Status | Evidence |
| --- | --- | --- | --- | --- | --- |
| A.6.1.2 | Objectives for responsible development | Yes | Measurable objectives, the SRS 10.7 gates | Implemented | [AI policy](ai-policy.md#objectives), [SRS 10.7](../srs.md) |
| A.6.1.3 | Responsible design and development processes | Yes | Every change by pull request, reviewed and checked in CI, with an ADR for each decision | Implemented | [Coding standards](../coding-standards.md), `make check` |
| A.6.2.2 | Requirements and specification | Yes | Requirement IDs for agents, models, budgets and responsible behavior | Implemented | [SRS 5](../srs.md) |
| A.6.2.3 | Design and development documentation | Yes | Architecture, ADRs and service map | Implemented | [Architecture](../architecture.md), [ADRs](../../README.md#architecture-decision-records) |
| A.6.2.4 | Verification and validation | Yes | Deterministic gates on held-out scenarios; model-judged gates on Claude | Partly: critical escalation and task success are judged on Claude in M14.7 | [Phase 12 evidence](../phases/phase-12-exit-gate.md), `make eval` |
| A.6.2.5 | Deployment | Yes | Signed images only, a versioned and locked model policy, releases and rollbacks by runbook | Implemented | [ADR 0054](../adr/0054-signed-images-checked-at-admission.md), [operations](../runbooks/operations.md), `make claude-policy-lock` |
| A.6.2.6 | Operation and monitoring | Yes | Dashboards and alerts for agents, cost, tools and Responsible AI, each with a runbook | Implemented | [Agent runbooks](../runbooks/agents.md), `make alerts-check` |
| A.6.2.7 | Technical documentation | Yes | System cards, contracts and the OpenAPI document | Implemented | [System cards](system-cards.md), [gRPC contracts](../grpc-contracts.md) |
| A.6.2.8 | Recording of event logs | Yes | A hash-chained audit trail; every run's trace, redacted | Implemented | `make audit-check`, `make trace-check` |

## A.7 Data for AI systems

| Control | Title | Applies | Why, and how WindOps meets it | Status | Evidence |
| --- | --- | --- | --- | --- | --- |
| A.7.2 | Data for development and enhancement | Yes | Evaluation data is synthetic and versioned; WindOps trains no model, on tenant data or any other; providers' own data handling was checked | Implemented | [Evaluation strategy](../evaluation-strategy.md) |
| A.7.3 | Acquisition of data | Yes | Telemetry only from credentialed devices; documents uploaded by permitted people; providers chosen by vendor checks | Implemented | [ADR 0015](../adr/0015-agent-stack-vendor-checks.md), `make telemetry-check` |
| A.7.4 | Quality of data | Yes | Quality labels on every sample; stale evidence rules | Implemented | `make data-quality-check`, `make stale-check` |
| A.7.5 | Data provenance | Yes | Frozen, hashed evidence; document revisions and citations; embeddings record their model | Implemented | `make fault-case-check`, `make citation-check` |
| A.7.6 | Data preparation | Yes | Telemetry summarized for agents; outside content wrapped; traces redacted | Implemented | [ADR 0028](../adr/0028-agents-read-the-frozen-telemetry-summarized.md), [ADR 0023](../adr/0023-agent-traces-redacted-before-export.md) |

## A.8 Information for interested parties

| Control | Title | Applies | Why, and how WindOps meets it | Status | Evidence |
| --- | --- | --- | --- | --- | --- |
| A.8.2 | Documentation and information for users | Yes | System cards; each screen says when an AI path is off, and labels generated hypotheses | Implemented | [System cards](system-cards.md), `make egress-check` |
| A.8.3 | External reporting | Yes | How to report a problem, in each system card and the incident runbook | Implemented | [AI incident runbook](../runbooks/ai-incidents.md) |
| A.8.4 | Communication of incidents | Yes | Who is told, and when, for each incident severity | Implemented | [AI incident runbook](../runbooks/ai-incidents.md#who-is-told) |
| A.8.5 | Information for interested parties | Yes | The AI governance crosswalk and this pack, published with the code | Implemented | [AI governance](../ai-governance.md) |

## A.9 Use of AI systems

| Control | Title | Applies | Why, and how WindOps meets it | Status | Evidence |
| --- | --- | --- | --- | --- | --- |
| A.9.2 | Processes for responsible use | Yes | People review findings and decide, with separation of duties; agents only draft | Implemented | [ADR 0033](../adr/0033-separation-of-duties-at-decision-time.md), `make full-flow-check` |
| A.9.3 | Objectives for responsible use | Yes | No action without a person, escalation of safety, budgets | Implemented | [AI policy](ai-policy.md#objectives) |
| A.9.4 | Intended use | Yes | Each system card states its purpose and what it is not for; tools and permissions enforce it | Implemented | [System cards](system-cards.md), `make agent-denial-check` |

## A.10 Third-party and customer relationships

| Control | Title | Applies | Why, and how WindOps meets it | Status | Evidence |
| --- | --- | --- | --- | --- | --- |
| A.10.2 | Allocating responsibilities | Yes | WindOps owns the platform; each tenant owns its egress choices, classifications and people | Implemented | [AI policy](ai-policy.md#roles-and-named-owners) |
| A.10.3 | Suppliers | Yes | Vendor checks on each provider; breakers and fallbacks for each; dependency audits and image scans | Implemented | [ADR 0015](../adr/0015-agent-stack-vendor-checks.md), `make chaos`, `make audit` |
| A.10.4 | Customers | Yes | Tenants control where their data goes; where a Saudi tenant's data may go under the PDPL is decided in M15.10 | Partly: the PDPL residency decision is M15.10 | [ADR 0048](../adr/0048-each-tenant-turns-off-its-egress-paths.md) |

## Changes

| Version | Date | Change |
| --- | --- | --- |
| 1 | 2026-12-03 | First statement (M14.6) |
