# AI incident response

What to do when WindOps's AI causes harm, nearly does, or acts against the [AI policy](../governance/ai-policy.md).
For the platform failing without the AI involved, use the [alert runbooks](README.md) instead. ISO/IEC 42001 clause 10
and A.8.4; NIST AI RMF MANAGE 4; NCA AI resilience.

## What counts

An **AI incident** is any of these, involving AIC-1 to AIC-4 in the
[policy's scope](../governance/ai-policy.md#scope-of-the-ai-management-system):

- an AI output acted on, or nearly acted on, that was wrong in a way that matters: a wrong diagnosis behind real work,
  or a draft work order missing a safety step;
- a safety-critical case not escalated;
- an agent acting beyond its authority, or trying to and only the platform stopping it;
- planted text steering an agent's output;
- tenant data reaching a provider against the tenant's switch, or another tenant;
- model cost far beyond what the work explains;
- a judge passing a release that should have failed.

Signs: a finding rejected or challenged with a note that says why it matters; the agent alerts, such as
[WindopsAgentToolFailing](agents.md#windopsagenttoolfailing) or [WindopsModelCostHigh](agents.md#windopsmodelcosthigh);
access denials naming an agent ([WindopsManyAccessDenials](security.md#windopsmanyaccessdenials)); the Responsible AI
dashboard's overrides and unsupported claims; and anyone's report. Anyone may report one, to any owner.

## Severity

| Severity | Means | Lead | Also involved |
| --- | --- | --- | --- |
| 1 | Harm to people, or likely; or data exposed to another tenant or an outsider | The capability's owner | AI management system owner, security, the tenant |
| 2 | A wrong AI output acted on, without harm; an agent exceeded its authority; planted text changed an output | The capability's owner | AI management system owner; security for authority or injection |
| 3 | A near miss a person or a control caught | The capability's owner | |
| 4 | A quality concern with no near miss | The capability's owner | |

When unsure, choose the higher severity. The owners are in the
[AI policy](../governance/ai-policy.md#roles-and-named-owners).

## Respond

1. **Contain.** Stop it spreading, before working out why.
   - Stop every agent: set `WINDOPS_INVESTIGATION_AGENTS=off` in `.env`, then `make config`. Investigations go on
     without agents.
   - Or stop one path for one tenant: its Tenant Administrator turns that egress switch off in the console
     ([ADR 0048](../adr/0048-each-tenant-turns-off-its-egress-paths.md)).
   - Hold any work order that rests on the output: a manager rejects it, with the incident as the reason.
2. **Preserve.** Keep what happened, and change none of it.
   - The case ID, run ID and time. The audit trail is append-only and hash-chained, and keeps every tool call, denial
     and decision; `make audit-check` proves the chain.
   - The run's LangSmith trace, its report, and the evidence snapshot, which cannot change.
   - Never delete or edit a record to tidy up.
3. **Assess.** Which capability; which tenants, cases and people are affected; whether others are exposed the same
   way; the severity, raised if need be.
4. **Tell** the people below, in the time given.
5. **Fix and verify.**
   - Add a regression scenario that reproduces it, so the fix is proven and it cannot come back unnoticed
     ([evaluation strategy](../evaluation-strategy.md)).
   - Fix the prompt, tool, rule or code, by pull request. A model or prompt change passes the SRS 10.7 gates before
     release (`make eval`).
   - Turn the agents back on only once the fix is released, by the lead's decision.
6. **Learn.** Within two weeks of closing it:
   - record it, as below;
   - update the [risk register](../governance/risk-register.md), and for severity 1 or 2, the capability's
     [impact assessment](../governance/impact-assessments.md);
   - bring it to the next [management review](../governance/audit-and-review.md#management-review).

## Who is told

| Who | When | Severity |
| --- | --- | --- |
| The capability's owner | At once | All |
| AI management system owner | Within a day | 1 and 2 |
| The affected tenant's administrators | Within a day, then when closed | 1, 2, and 3 if their data was involved |
| People whose work rested on the output | As soon as contained | 1 and 2 |
| The provider, if its service caused it | When found | Any |
| Regulators where the tenant operates | As the law requires | When the law requires it |

Personal data breached, under the Saudi PDPL, is reported to SDAIA, and to the people affected where it may harm them,
within the time its implementing regulations set; at the time of writing that is 72 hours from becoming aware of it.
Check the current text, and the NCA's own requirements for a cybersecurity incident, when it happens. M15.10 maps where
personal data lives.

## Record

Each incident is recorded in `docs/governance/incidents/`, as `YYYY-MM-DD-short-name.md`, with:

| Field | |
| --- | --- |
| Severity, lead, dates | Found, contained, closed |
| Capability | AIC-1 to AIC-4 |
| What happened | Facts only, with case, run and trace IDs |
| Who was affected, and who was told | With the times |
| Cause | Why the controls did not stop it |
| Fix | The pull request, and the regression scenario that proves it |
| Risk register | The risk updated or added |

No AI incident has been recorded yet.
