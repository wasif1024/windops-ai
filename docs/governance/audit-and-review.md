# Internal audit and management review

**Version 1, 2026-12-03.** How the AI management system checks itself (ISO/IEC 42001 clauses 9.2 and 9.3; NIST AI
RMF GOVERN 1.5). The internal audit asks whether the system works as written; the management review decides what to
change.

## The cycle

| What | When | By | Record |
| --- | --- | --- | --- |
| Internal audit | Before any tenant relies on the AI, then yearly, and after a severity 1 AI incident | The internal auditor, who does not audit their own work | `docs/governance/reviews/YYYY-MM-DD-audit.md` |
| Management review | After each internal audit, and at least yearly | The AI management system owner, with every owner | `docs/governance/reviews/YYYY-MM-DD-review.md` |
| Risk register review | At each management review, and when a risk's trigger occurs | Each risk's owner | The [risk register](risk-register.md)'s change log |
| Impact assessment review | On its [review triggers](impact-assessments.md#review-triggers) | The capability's owner | The assessment's version |

The first internal audit is due before any tenant relies on the AI. None has been held yet.

## Internal audit checklist

For each item, the auditor records *conforms*, *minor finding* or *major finding*, with what they saw. Every
**Evidence** command is one anyone can run; the auditor runs them, rather than reading earlier output. Findings go to
the management review, each with an owner and a date.

| # | Asks | Clause or control | Evidence |
| --- | --- | --- | --- |
| 1 | Is the scope current: every AI capability in use listed, and nothing listed that is gone? | 4.3, A.4.2 | [AI policy](ai-policy.md#scope-of-the-ai-management-system), the Claude policy's roles, the agents in `agents/` |
| 2 | Is the policy approved, current, and known to the people it names? | 5.2, A.2.2, A.2.4 | [AI policy](ai-policy.md#review) |
| 3 | Does every role have a named person, who knows it? | 5.3, A.3.2 | [AI policy](ai-policy.md#roles-and-named-owners) |
| 4 | Does every risk have an owner, a treatment, and a current score? Are high residual risks accepted on record? | 6.1, 8.2, 8.3 | [Risk register](risk-register.md) |
| 5 | Was every capability assessed, and assessed again after each change on its triggers? | 6.1.4, 8.4, A.5.2 | [Impact assessments](impact-assessments.md), the git history of `agents/` and the Claude policy |
| 6 | Does each Statement of Applicability entry hold, by sampling at least five entries' evidence? | 6.1.3 | [Statement of Applicability](statement-of-applicability.md) |
| 7 | Are the objectives measured, and met? | 6.2, 9.1 | `make eval`, the latest [phase evidence](../phases/README.md) |
| 8 | Did every model, effort or prompt change pass the gates before release? | 8.1, A.6.2.4, A.6.2.5 | The Claude policy's lock and git history, each release's `make eval` report |
| 9 | Do agents still act only as allowed? | A.9.2, A.9.4 | `make agent-denial-check`, `make agent-tools-check`, `make full-flow-check` |
| 10 | Do tenants' egress choices and redaction still hold? | A.7.6, A.10.4 | `make egress-check`, `make trace-check` |
| 11 | Are the audit trail and traces complete and intact? | A.6.2.8 | `make audit-check` |
| 12 | Were AI incidents handled by the runbook, and their lessons applied? | 10.2, A.8.4 | `docs/governance/incidents/`, the [runbook](../runbooks/ai-incidents.md) |
| 13 | Are the system cards true to what the capabilities do and how they were evaluated? | 7.4, A.8.2 | [System cards](system-cards.md), the latest evaluation report |
| 14 | Are the AI's alerts routed to their owners, each with a runbook? | 9.1, A.6.2.6 | `make alerts-check`, `make runbooks-check` |
| 15 | Did the last management review's actions get done? | 10.1 | The last review's record |

## Management review

The AI management system owner reviews, with every owner:

**Inputs**
- the last internal audit's findings, and actions from the last review;
- changes inside and outside: new capabilities, models, providers, tenants, laws and standards;
- the objectives' results: the SRS 10.7 gates, and the Responsible AI dashboard's escalations, overrides and
  unsupported claims;
- AI incidents and their lessons;
- the risk register, and risks accepted;
- feedback from tenants and users, and concerns raised;
- whether the resources are enough.

**Outputs**, recorded with an owner and a date each:
- changes to the policy, scope, objectives or owners;
- risks to treat further, or accept;
- resources needed;
- whether the AI may go on being used as it is.
