# Runbooks

What to do when WindOps alerts, when it is in trouble, and for its routine work. Written for whoever is on call for an
owner, and for whoever operates the platform.

| Runbook | For |
| --- | --- |
| [Platform alerts](platform.md) | Services, data stores, events and backups |
| [Fleet alerts](fleet.md) | Telemetry from the turbines, and the weather |
| [Security alerts](security.md) | Sign-ins, refusals, and administrators' own actions |
| [Agent alerts](agents.md) | Investigation runs, their tools, and Claude's cost |
| [Evaluation alerts](evaluation.md) | The daily live suite |
| [Operating procedures](operations.md) | Start and stop, releases and rollbacks, settings, scaling, secrets, backups |
| [Recovery procedures](recovery.md) | Restart storms, expired tokens, a full disk, connections, restores, losing the cluster |
| [AI incident response](ai-incidents.md) | When the AI causes harm, nearly does, or acts against the AI policy |

## When an alert arrives

Every alert has an owner and a severity, and Alertmanager sends it to that owner
([observability](../observability.md#alerts), [ADR 0052](../adr/0052-alerts-routed-by-owner-and-severity.md)):

| Severity | Means | Act |
| --- | --- | --- |
| critical | Something people use is down | At once. It pages the owner, and again every hour |
| warning | Something is wrong, or soon will be | The same working day. It goes to the owner's queue |
| info | Something happened that someone should know | Read it. It is recorded |

1. `make firing` lists every alert firing or pending now, each with its summary and its runbook's link. Every
   alert's `runbook_url` leads to its section below.
2. Follow that runbook. Each says what the alert means, then **Check** (commands that only read), **Fix**, and
   **Confirm**.
3. Many alerts at once usually have one cause. A critical alert holds back its owner's warnings in the same namespace,
   so start with it, and look at the [recovery procedures](recovery.md) first if the platform as a whole is unwell.
4. `make metric QUERY='<PromQL>'` asks Prometheus anything else, and only reads. Grafana's dashboards show the same
   over time: `make observability-forward`, then http://127.0.0.1:3000.

## Every alert

| Alert | Owner | Severity |
| --- | --- | --- |
| [WindopsTargetDown](platform.md#windopstargetdown) | platform | critical |
| [WindopsDataStoreDown](platform.md#windopsdatastoredown) | platform | critical |
| [WindopsCircuitBreakerOpen](platform.md#windopscircuitbreakeropen) | platform | warning |
| [WindopsBulkheadRejecting](platform.md#windopsbulkheadrejecting) | platform | warning |
| [WindopsPodRestarting](platform.md#windopspodrestarting) | platform | warning |
| [WindopsServiceErrors](platform.md#windopsserviceerrors) | platform | warning |
| [WindopsServiceSlow](platform.md#windopsserviceslow) | platform | warning |
| [WindopsDeadLetterMessages](platform.md#windopsdeadlettermessages) | platform | warning |
| [WindopsOutboxBacklog](platform.md#windopsoutboxbacklog) | platform | warning |
| [WindopsOutboxRowsSetAside](platform.md#windopsoutboxrowssetaside) | platform | warning |
| [WindopsConsumerLag](platform.md#windopsconsumerlag) | platform | warning |
| [WindopsBackupMissed](platform.md#windopsbackupmissed) | platform | warning |
| [WindopsTelemetryStale](fleet.md#windopstelemetrystale) | fleet | warning |
| [WindopsTelemetrySilent](fleet.md#windopstelemetrysilent) | fleet | warning |
| [WindopsTelemetryDelayed](fleet.md#windopstelemetrydelayed) | fleet | warning |
| [WindopsTelemetryRejected](fleet.md#windopstelemetryrejected) | fleet | warning |
| [WindopsRequestsShed](fleet.md#windopsrequestsshed) | fleet | warning |
| [WindopsWeatherStale](fleet.md#windopsweatherstale) | fleet | warning |
| [WindopsManyFailedSignIns](security.md#windopsmanyfailedsignins) | security | warning |
| [WindopsManyAccessDenials](security.md#windopsmanyaccessdenials) | security | warning |
| [WindopsSustainedRateLimiting](security.md#windopssustainedratelimiting) | security | warning |
| [WindopsBreakGlassStarted](security.md#windopsbreakglassstarted) | security | info |
| [WindopsAdministratorRoleGranted](security.md#windopsadministratorrolegranted) | security | info |
| [WindopsAgentBudgetExhausted](agents.md#windopsagentbudgetexhausted) | agents | warning |
| [WindopsAgentRunsPausedClaudeDown](agents.md#windopsagentrunspausedclaudedown) | agents | warning |
| [WindopsAgentTracesDropped](agents.md#windopsagenttracesdropped) | agents | warning |
| [WindopsAgentToolFailing](agents.md#windopsagenttoolfailing) | agents | warning |
| [WindopsModelCostHigh](agents.md#windopsmodelcosthigh) | agents | warning |
| [WindopsLiveSuiteFailing](evaluation.md#windopslivesuitefailing) | evaluation | warning |
| [WindopsLiveSuiteStopped](evaluation.md#windopslivesuitestopped) | evaluation | warning |

## How the runbooks are kept true

- `tests/test_runbooks.py` fails if an alert has no runbook, or links the wrong one; if a runbook's alert, owner or
  severity differs from its rule; if a runbook names a `make` target or a document that does not exist; or if a
  **Check** command could change anything.
- `make runbooks-check` runs every **Check** command on the cluster, and proves each loaded alert links its runbook.
- A procedure marked rehearsed was carried out on the local cluster on the date given. One marked not yet rehearsed
  has not been.
