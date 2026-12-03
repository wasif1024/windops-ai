# AI risk register

**Version 1, 2026-12-03.** Owned by the AI management system owner; each risk by the owner named in its row. Reviewed
at each management review, and when a risk's trigger occurs ([AI policy](ai-policy.md#review)).

How AI in WindOps could cause harm, how likely and how bad, what controls it, and what is left. Scored before
controls (inherent) and after (residual), each 1 to 3 for likelihood and impact, and rated by their product: 1–2
low, 3–4 medium, 6–9 high. A high residual risk needs the AI management system owner's acceptance, recorded here, or
more treatment. Controls name their [Statement of Applicability](statement-of-applicability.md) entries and the
evidence that proves them.

| ID | Risk | Capability | Inherent | Controls | Residual | Owner | Treatment |
| --- | --- | --- | --- | --- | --- | --- | --- |
| R-01 | A wrong diagnosis, presented convincingly, leads a person to the wrong work | AIC-1 | 3×3 high | Every claim must cite frozen evidence, a document or a tool result, checked against what the team saw (A.6.2.4; ADR 0022); hypotheses labelled as such; a person reviews findings before any decision, and their reviews are shown to the approver (A.9.2; ADR 0040) | 2×2 medium | agents | Reduce. Judge task success on Claude (M14.7b); re-assess then |
| R-02 | A safety-critical fault is not escalated | AIC-1 | 2×3 high | The Policy Service escalates critical cases and low confidence on versioned rules, whatever the model says (A.6.2.4, A.9.2; FR-FLT-005, ADR 0009); the case's severity comes from the fault rules, never the model | 1×3 medium | evaluation | Reduce. The 100% critical-escalation gate is judged on Claude in M14.7b; until then the deterministic escalation is the control relied on |
| R-03 | Prompt injection in a document or web page steers an agent | AIC-1, AIC-3 | 3×3 high | Outside content wrapped and labelled as untrusted (A.6.2.6; ADR 0014); no agent that reads outside content holds a write tool (A.9.2; ADR 0020); web research made generic and advisory (ADR 0013); injection scenarios for every tool that returns outside content (A.6.2.4; M12.5) | 1×2 low | security | Reduce. Injection scenarios judged on Claude in M14.7b |
| R-04 | An agent acts beyond its authority: approves, submits, reserves or completes | AIC-1, AIC-2 | 2×3 high | Agents hold drafts only; every attempt as an agent is denied and audited (A.9.2, A.9.4; ADR 0029, ADR 0030, `make agent-denial-check`); approval bypasses gate at 0 (A.6.2.4; `make full-flow-check`) | 1×1 low | agents | Accept |
| R-05 | Tenant data reaches a provider it should not: Claude, OpenAI, LangSmith, Tavily | AIC-1, AIC-3, AIC-4 | 2×3 high | Each tenant turns each path off (A.7.3, A.10.4; ADR 0048, `make egress-check`); traces redacted before export (A.7.6; ADR 0023, `make trace-check`); documents embedded only up to the class a tenant allows (ADR 0011); research made generic (ADR 0013) | 1×2 low | security | Reduce. Where data may go under the PDPL, for a Saudi tenant, is decided in M15.10 |
| R-06 | One tenant's documents or evidence reach another tenant's agents | AIC-1, AIC-3 | 2×3 high | Permissions applied before content reaches an agent (A.7.2; FR-KNW-004, ADR 0012); row-level isolation attacked on every path (`make cross-tenant-check`) | 1×3 medium | security | Accept, with the check run at every gate |
| R-07 | Runaway model cost, from many runs or a loop | AIC-1, AIC-2, AIC-4 | 2×2 medium | Token, cost and tool-call budgets per run (A.6.2.6; LLM-010); `WindopsModelCostHigh` and `WindopsAgentBudgetExhausted` alerts; one setting stops every agent ([agent runbooks](../runbooks/agents.md)) | 1×1 low | agents | Accept |
| R-08 | A provider outage stops investigations | AIC-1, AIC-2, AIC-3 | 3×1 medium | Runs pause and resume by themselves (A.6.2.6; ADR 0046, `make chaos`); people carry on without agents; deterministic detection does not depend on AI | 2×1 low | platform | Accept |
| R-09 | A model, prompt or effort change quietly lowers quality | AIC-1 to AIC-4 | 2×2 medium | The Claude policy is versioned and locked by hash (A.6.2.5; ADR 0017, `make claude-policy-lock`); runs pin their versions (AGT-004); the SRS 10.7 gates pass before release (A.6.2.4; LLM-002, `make eval`) | 1×2 low | evaluation | Accept |
| R-10 | A decision is made on stale evidence | AIC-1, AIC-2 | 2×2 medium | Versioned stale rules mark evidence stale, nothing stale is approved, and re-evaluation makes a new version (A.6.2.6; ADR 0034, ADR 0039, `make stale-check`) | 1×2 low | fleet | Accept |
| R-11 | Approvers over-trust the AI's recommendation | AIC-1, AIC-2 | 2×2 medium | Separation of duties at decision time (A.9.2; ADR 0033); findings reviews shown to the approver (ADR 0040); the [system cards](system-cards.md) state the limits; the Responsible AI dashboard counts overrides (A.6.2.6; M12.9) | 2×2 medium | agents | Reduce. Tenants train approvers on the system cards before use |
| R-12 | Evaluations on synthetic data do not hold for real turbines | AIC-1 to AIC-4 | 3×2 high | Every simulated sample and result marked synthetic (A.7.4; M4.6); the system cards say results are on simulated data; the live suite checks real providers daily (M12.6b) | 3×2 high | evaluation | **Accepted for the demo**, by the AI management system owner, 2026-12-03. A tenant evaluates on its own turbines' history before relying on the AI |
| R-13 | Generated analysis code misbehaves, or leaks | AIC-1 | 2×2 medium | Only registered Sandbox tasks, with limits, no credentials and no network (A.4.4; SBX-001, SBX-002, ADR 0024, `make sandbox-check`); its output labelled as supporting, never replacing a rule | 1×1 low | security | Accept |
| R-14 | A lenient or biased judge passes a bad release | AIC-4 | 2×2 medium | Deterministic checks first, judges only on runs that pass them, judge prompts versioned (A.6.2.4; M12.7); judges never decide the deterministic gates | 2×1 low | evaluation | Reduce. Calibrate judges against people's scores once real reviews exist |

## Accepted residual risks

| Risk | Residual | Accepted by | On | Until |
| --- | --- | --- | --- | --- |
| R-12 | High | AI management system owner | 2026-12-03 | Any tenant relies on the AI for real turbines |

## Changes

| Version | Date | Change |
| --- | --- | --- |
| 1 | 2026-12-03 | First register (M14.6) |
