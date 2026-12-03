# AI governance pack

The documents an AI management system needs, for WindOps's own AI, and an auditor's way in. They answer the gaps the
[AI governance crosswalk](../ai-governance.md) found against ISO/IEC 42001, the NIST AI RMF, the NCA's AI
Cybersecurity Guidelines and SDAIA's principles. They align WindOps with those sources for review. They are not a
certification: an organization is certified, not software.

| Document | Answers | ISO/IEC 42001 | NIST AI RMF |
| --- | --- | --- | --- |
| [AI policy](ai-policy.md) | What AI is used, for what, within which limits, and who answers for it | 4.3, 5.2, 5.3, A.2, A.3 | GOVERN 1, 2 |
| [Risk register](risk-register.md) | How the AI could cause harm, what controls it, and what is left | 6.1, 8.2, 8.3 | MAP, MANAGE 1 |
| [Impact assessments](impact-assessments.md) | Who each capability affects, and how | 6.1.4, 8.4, A.5 | MAP 1 to 5 |
| [System cards](system-cards.md) | What each capability is for, not for, tested on, and where it falls short | A.6.2.7, A.8.2 | MEASURE 2.8, 2.9 |
| [Statement of Applicability](statement-of-applicability.md) | Every Annex A control, whether it applies, and its evidence | 6.1.3 | |
| [AI incident runbook](../runbooks/ai-incidents.md) | What counts as an AI incident, who decides, and who is told | 10.2, A.8.4 | MANAGE 4 |
| [Internal audit and management review](audit-and-review.md) | How the system checks itself, and changes | 9.2, 9.3 | GOVERN 1.5 |

## The AI capabilities

| ID | Capability | Owner |
| --- | --- | --- |
| AIC-1 | Fault investigation | agents |
| AIC-2 | Maintenance planning | agents |
| AIC-3 | Knowledge retrieval | agents |
| AIC-4 | Evaluation judges | evaluation |

## How the pack is kept true

`tests/test_governance_pack.py` fails if:
- the Statement of Applicability does not list each of Annex A's 38 controls exactly once, each with whether it
  applies, why, its status and its evidence;
- a capability lacks its impact assessment or its system card, or a document names one the policy does not;
- a risk has no owner from the policy, no treatment, or cites a control the Statement does not have;
- a high residual risk has not been accepted on record;
- an owner the alerts are routed to is missing from the policy;
- any link in the pack is broken, or any `make` target it names does not exist.

The tests run on every pull request, and so at every gate. A capability, model or provider added without its
documents fails them.
