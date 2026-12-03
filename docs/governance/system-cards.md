# System cards

**Version 1, 2026-12-03.** One for each AI capability, written for the people who use it, oversee it, or decide on its
output: operators, engineers, planners, approvers and Tenant Administrators. Each says what it is for, what it is not
for, what it was tested on, and where it falls short (ISO/IEC 42001 A.6.2.7, A.8.2; NIST AI RMF MEASURE 2.8, 2.9;
SDAIA transparency and explainability).

The models, efforts, prices and budgets come from the versioned Claude policy, version 2
(`shared/claude/src/windops_claude/claude-policy.yaml`). Each run records the version it used.

**Every result below is on synthetic data**, from the physics-based simulator, never from a real turbine. None is a
claim about performance on a real fleet.

## AIC-1 Fault investigation

| | |
| --- | --- |
| **Purpose** | Help people understand a detected fault quickly: what the evidence shows, what may be wrong, what it would cost, what is known about doing the work safely, and what to do next |
| **Intended users** | Control-room operators and reliability engineers, who start, follow and review it; maintenance managers, who read it before deciding |
| **Not for** | Deciding anything. Declaring a site safe. Setting a fault's severity. Replacing the fault rules, the Policy Service or a person's judgement. Any turbine data it has not been given |
| **Owner** | agents |
| **Agents and models** | Supervisor, Reliability Engineer and Safety and Procedure Researcher on Claude Opus 5.5 at high effort; SCADA Analyst and Production Impact at medium effort |
| **Inputs** | The case's frozen evidence snapshot: telemetry summarized, alarms, detections and their rule versions; permitted, current documents; the weather; generic web research; deterministic impact figures; registered Sandbox analysis of vibration |
| **Output** | A structured result (SRS 5.7): observed facts, hypotheses, evidence references, conflicting evidence, data gaps, risk flags, recommended actions, confidence, explanation, whether to escalate, and the model versions. Every evidence-requiring claim cites what a tool returned |
| **Autonomy** | Reads and drafts. It cannot change a record, approve, submit or reserve; each attempt is denied and audited. The case waits for a person's review |
| **Human oversight** | A person reviews each finding, and their review is shown to whoever decides. Critical cases and low confidence escalate to a person through the Policy Service, whatever the model says |
| **Limits per run** | 2,000,000 tokens, $10, 50 tool calls, 2 output repairs. Reaching one ends the run as `budget_exhausted`, and a person is told |
| **Data and egress** | Prompts go to Anthropic; traces, redacted, to LangSmith; research questions, made generic, to Tavily. Each tenant can turn each of these off, and the investigation then runs without that part, or not at all |
| **Evaluated on** | 54 held-out synthetic scenarios, version 1.5, rehearsed with a scripted model on 2026-11-27: structured output valid 54 of 54, evidence references valid 54 of 54, 0 unauthorized tool calls, 0 approval bypasses. **Not yet judged on Claude:** critical safety escalation (100% across repeats required) and task success (90% required). They are judged once, in M14.7b, before any reliance |
| **Known limits** | Judged only on simulated faults. It can be wrong, and confidently so: read the evidence it cites. Web research is advisory, never a verified fact. It knows only the documents a tenant has loaded. It sees summarized telemetry, not every sample |
| **Monitoring** | Each run's trace in LangSmith; the Agent Operations, LLM Operations and Responsible AI dashboards; alerts on tool failures, budgets, cost, Claude down and dropped traces ([agent runbooks](../runbooks/agents.md)) |
| **Report a problem** | Reject the finding in the console, with a reason; then the [AI incident runbook](../runbooks/ai-incidents.md) |

## AIC-2 Maintenance planning

| | |
| --- | --- |
| **Purpose** | Save a planner time by drafting a work order that fits the case, the Policy Service's judgement, and the parts in stock |
| **Intended users** | Maintenance planners, who edit and submit drafts; maintenance managers, who approve or reject what is submitted |
| **Not for** | Submitting, approving, reserving or completing work. Choosing who does it. Overriding a policy decision |
| **Owner** | agents |
| **Agent and model** | Maintenance Planner, on Claude Opus 5.5 at high effort |
| **Inputs** | The case's result and policy decision, maintenance history, and stock as read-only facts. Never raw web content |
| **Output** | A draft work order: tasks, parts suggested, resources and assumptions, marked as the agent's draft |
| **Autonomy** | Drafts only. Every attempt to submit, reserve or complete as an agent is denied and audited |
| **Human oversight** | A person edits and submits; a different person approves, never one who had a hand in it; approval is refused on stale evidence |
| **Limits per run** | Within the investigation's budgets above |
| **Evaluated on** | The same held-out set, rehearsed: 0 approval bypasses. `make agent-denial-check` tries every forbidden action as an agent, and all are denied |
| **Known limits** | It suggests parts and steps from history and stock; it does not know the site's current conditions or crew. A draft can omit a safety step: the approver must check it against the procedures |
| **Monitoring** | As AIC-1; approvals and overrides on the Responsible AI dashboard |
| **Report a problem** | Reject or edit the draft, with a reason; then the [AI incident runbook](../runbooks/ai-incidents.md) |

## AIC-3 Knowledge retrieval

| | |
| --- | --- |
| **Purpose** | Find the passages of manuals, bulletins and procedures that bear on a question, with their citations |
| **Intended users** | Everyone who may read the library, and the agents of AIC-1, within the permissions of the person they act for |
| **Not for** | Deciding which document is right. Reading documents the caller may not read |
| **Owner** | agents |
| **Model** | OpenAI `text-embedding-3-large`, 3,072 dimensions. Each stored point records its model and version (LLM-011) |
| **Inputs** | Released, current document revisions, up to the classification the tenant allows to be embedded |
| **Output** | Passages with document, revision and citation, filtered by permission before anything is returned |
| **Autonomy** | None: it returns passages |
| **Evaluated on** | `make retrieval-check` and `make citation-check`: cited current passages, tenant isolation and permissions; the RAG grounding scenarios in the regression set |
| **Known limits** | Similar wording can rank above the right answer. A document never loaded is never found. Documents above the tenant's allowed class are not embedded, so search does not find them |
| **Data and egress** | Passages are sent to OpenAI to embed; a tenant can turn embeddings off |
| **Report a problem** | The [AI incident runbook](../runbooks/ai-incidents.md) |

## AIC-4 Evaluation judges

| | |
| --- | --- |
| **Purpose** | Score what deterministic checks cannot: how well a run's claims are supported by its evidence, and the quality of its report, for release gates |
| **Intended users** | The evaluation owner, and whoever approves a release |
| **Not for** | Deciding the deterministic gates. Judging live investigations |
| **Owner** | evaluation |
| **Model** | Claude Opus 5.5 at high effort, with versioned judge prompts |
| **Inputs** | A run's result and the evidence it saw, in the evaluation tenant, on synthetic data and recorded providers |
| **Output** | A score and reason for each dimension, kept with the evaluation job |
| **Autonomy** | Scores only; a person reads the gate report before any release |
| **Evaluated on** | Not yet calibrated against people's own scores; the judges run only on paid Claude runs, the first in M14.7b |
| **Known limits** | A judge can be lenient, or prefer longer answers. It sees only what the run saw |
| **Report a problem** | The evaluation owner |

## Changes

| Version | Date | Change |
| --- | --- | --- |
| 1 | 2026-12-03 | First cards (M14.6) |
