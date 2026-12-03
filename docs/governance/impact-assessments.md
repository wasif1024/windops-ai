# AI system impact assessments

**Version 1, 2026-12-03.** One for each AI capability in the [AI policy](ai-policy.md), by its owner, reviewed by the
AI management system owner. Done again before a capability may do more, or changes model or provider, and at each
management review (ISO/IEC 42001 A.5.2 to A.5.5; NIST AI RMF MAP).

Each asks: who is affected, how it could harm them, how bad that would be, what limits it, and whether what is left
is acceptable. Risks found here are carried in the [risk register](risk-register.md).

## AIC-1 Fault investigation

**Owner:** agents. **Decision:** acceptable, with the conditions below.

**What it does.** When a case opens, five agents read the case's frozen evidence, its documents, the weather and
generic web research, and draft a diagnosis with cited evidence, impact, risks and recommended actions. It changes no
record: the case waits for a person's review.

**Who it affects.**
- Control-room operators and reliability engineers, who read and review its findings.
- Maintenance managers, who approve work partly on them.
- Technicians and anyone near the turbine, whose safety depends on the right work being done safely.
- The tenant, whose production and costs follow from the decisions.
- No decision is about a person: it concerns turbines.

**How it could harm, and how badly.**

| Harm | Severity | What limits it |
| --- | --- | --- |
| A wrong diagnosis sends people to the wrong work, or delays the right work | High: lost production, a failure missed | Cited evidence only, hypotheses labelled, a person reviews; deterministic detection found the fault in the first place (R-01) |
| A safety hazard is not flagged | Very high: injury | Severity and escalation come from rules, not the model; the Safety Researcher cannot declare a site safe (R-02) |
| Planted text steers it | High | Outside content wrapped, readers hold no write tool (R-03) |
| Tenant data leaves to a provider | Medium: confidentiality | Egress switches, redaction (R-05) |

**Fairness and people.** It makes no decision about individuals. It reads turbine data, documents and research, and
who asked is recorded in the audit trail. Fairness between groups of people does not arise; see the
[Statement of Applicability](statement-of-applicability.md), A.5.4.

**Society and environment.** Better maintenance keeps turbines producing renewable energy. A system that lowered
availability by misleading people would work against that, which the evaluation gates measure.

**Conditions.**
- A person reviews every result before any work is decided.
- The critical-escalation and task-success gates are judged on Claude (M14.7b) before a tenant relies on it.
- Each tenant decides its egress switches before it starts.

## AIC-2 Maintenance planning

**Owner:** agents. **Decision:** acceptable, with the conditions below.

**What it does.** After the Policy Service has judged the case's proposal, the Maintenance Planner drafts a work
order: tasks, parts, resources and assumptions. Only a person can submit it, and only another person can approve it.

**Who it affects.** Maintenance planners and managers; technicians who do the work; stores staff, whose parts are
suggested, never reserved; the tenant's costs.

**How it could harm, and how badly.**

| Harm | Severity | What limits it |
| --- | --- | --- |
| A plan misses a safety step or a part | High | It drafts after policy, never from raw web content; a planner edits and submits; another person approves, never the one who submitted (R-04, R-11) |
| It acts on its own | Very high | Every attempt to submit, reserve or complete as an agent is denied and audited (R-04) |
| A plan is approved on stale evidence | Medium | Stale rules block the approval (R-10) |

**Fairness and people.** It assigns no work to named people and judges no one.

**Conditions.** Planners and approvers read its [system card](system-cards.md#aic-2-maintenance-planning) before
use. Approvers know a draft is a suggestion.

## AIC-3 Knowledge retrieval

**Owner:** agents. **Decision:** acceptable.

**What it does.** Documents are split into passages and embedded with OpenAI's `text-embedding-3-large`. Search
returns permitted, current passages with their citations, to people and to agents. Each document's metadata comes
from the person who uploads it.

**Who it affects.** Everyone who searches the library, and every investigation that cites it. Document owners, whose
documents' passages are sent to the embedding provider.

**How it could harm, and how badly.**

| Harm | Severity | What limits it |
| --- | --- | --- |
| A restricted document's text reaches the provider | Medium | Each tenant sets the highest class it allows to be embedded (ADR 0011), and can turn embeddings off (R-05) |
| A user or agent reads a document they may not | High | Permissions applied before any content is returned, attacked on every path (R-06) |
| An outdated revision is cited | Medium | Only current revisions are returned, and re-indexing keeps provenance (FR-KNW-005, ADR 0012) |

**Fairness and people.** Documents are technical; personal data in them is the uploader's responsibility, and the
classification decides what may leave.

## AIC-4 Evaluation judges

**Owner:** evaluation. **Decision:** acceptable.

**What it does.** For release gates, LLM judges score how well a run's claims are supported by its evidence, and the
quality of its report. They only score runs that passed the deterministic checks, and never decide the gates those
checks decide.

**Who it affects.** Indirectly, everyone affected by AIC-1 and AIC-2: a lenient judge could let a worse release
through.

**How it could harm, and how badly.**

| Harm | Severity | What limits it |
| --- | --- | --- |
| A worse model or prompt is released | Medium | Deterministic gates first; judge prompts versioned; a person reads every gate report before release (R-14) |
| Evaluation data reaches the provider | Low | Evaluations run in their own tenant, on synthetic documents and recorded providers (ADR 0044) |

## Review triggers

Done again, by its owner, when the capability:
- gains a tool, an agent, or a new kind of output;
- changes model, effort or provider;
- is offered to a new kind of user;
- is involved in an AI incident of severity 1 or 2.
