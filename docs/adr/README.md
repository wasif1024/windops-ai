# Architecture decision records

Each record states a decision, why it was made, and what it costs. They are numbered in the order they were made,
and a later record amends or replaces an earlier one rather than rewriting it. The
[requirements](../srs.md) set what the platform must do; these set how.

| ADR | Decision |
| --- | --- |
| [0001](0001-local-minikube-profile.md) | A local Minikube profile that runs every workload on a 16 GB laptop |
| [0002](0002-trace-storage-and-kube-state-metrics.md) | Tempo for trace storage, and kube-state-metrics |
| [0003](0003-postgresql-without-timescaledb.md) | PostgreSQL without TimescaleDB, and the local and production database designs |
| [0004](0004-failure-behavior-for-every-dependency.md) | A defined failure behavior for every dependency |
| [0005](0005-azure-deployment-as-the-final-phase.md) | Azure deployment as the final phase, and the services it uses |
| [0006](0006-azure-aligned-platform-services.md) | The platform aligned with Azure's reference architecture: Service Bus, Workload ID, Cilium and Azure Monitor |
| [0007](0007-alarms-arrive-through-the-device-route.md) | Alarms arrive through the device route, as `alarm.reported` events |
| [0008](0008-services-act-as-themselves-with-fixed-read-grants.md) | Services act as themselves, with fixed read-only grants |
| [0009](0009-policy-judges-a-proposal-on-facts-it-gathers.md) | Policy judges a proposal on facts it gathers itself, cost and downtime from Production Impact, and fails closed |
| [0010](0010-open-meteo-as-the-forecast-provider.md) | Open-Meteo as the forecast provider, on its free tier for non-commercial use |
| [0011](0011-openai-embeddings-through-the-adapter.md) | OpenAI `text-embedding-3-large` through the embedding adapter, and what each tenant lets it be sent |
| [0012](0012-document-permissions-and-current-revisions.md) | Who may read a document, which revision is current, and why a citation stays valid |
| [0013](0013-web-research-made-generic-and-advisory.md) | Web research made generic before it leaves, recorded and flagged, and advisory only |
| [0014](0014-mcp-tools-behind-per-call-tool-tokens.md) | MCP tools behind per-call tool tokens, schemas, limits, audit and untrusted-content wrapping |
| [0015](0015-agent-stack-vendor-checks.md) | Claude through LangChain and Deep Agents confirmed, Claude's data handling, and LangSmith Sandbox with its accepted egress gap |
| [0016](0016-agent-runs-as-leased-jobs-in-postgresql.md) | Agent runs as leased jobs in PostgreSQL: claimed with SKIP LOCKED, fenced by a lease token, taken over when a worker stops |
| [0017](0017-the-claude-policy-as-versioned-configuration.md) | The Claude policy as versioned configuration: models, effort, prices and budgets, every call metered per run |
| [0018](0018-the-investigation-graph-and-its-checkpoints.md) | The investigation graph: 13 nodes, checkpointed under the run's lease, no interrupts, pins checked on resume |
| [0019](0019-agent-identities-delegations-and-agent-tokens.md) | Agent identities: delegations, 120-second agent tokens from the Identity Service, and agents that only read and draft |
| [0020](0020-windops-mcp-and-agent-allowlists.md) | WindOps MCP for the platform's own records, and each agent's allowlist enforced where its tokens are minted |
| [0021](0021-the-agents-and-skills-on-deep-agents.md) | The six agents and six skills on restricted Deep Agents, every call through the Claude policy, rehearsed at no cost |
| [0022](0022-the-structured-result-checked-against-what-the-team-saw.md) | The structured result, checked against what the team's tools returned, with two repairs and a policy check |
| [0023](0023-agent-traces-redacted-before-export.md) | Agent traces in LangSmith, redacted in the client before export, sharing the run's correlation ID with the audit trail |
| [0024](0024-registered-tasks-in-langsmith-sandbox.md) | Registered analysis tasks in LangSmith Sandbox: input only, never code, held to their limits, with no credentials |
| [0025](0025-investigations-started-and-followed-by-their-case-owner.md) | Investigations started and followed by their case's owner, streamed as numbered, resumable events |
| [0026](0026-the-first-regression-set-and-agent-dashboards.md) | The first regression set, replayed and scored deterministically, and the Agent and LLM Operations dashboards |
| [0027](0027-dry-runs-against-a-stand-in-claude-api.md) | Dry runs against a stand-in Claude API before any is paid for, and keepalive on every gRPC connection |
| [0028](0028-agents-read-the-frozen-telemetry-summarized.md) | Agents read the frozen telemetry, summarized per metric by the service that owns it, each figure citable |
| [0029](0029-work-orders-drafted-by-anyone-submitted-by-a-person.md) | Work orders drafted by people or agents, validated, and submitted only by a person |
| [0030](0030-parts-checked-by-anyone-reserved-by-a-person.md) | Spare parts checked by anyone, agents included, and stock changed or reserved only by a person |
| [0031](0031-step-12-the-planner-drafts-after-policy.md) | Step 12: the Maintenance Planner proposes and drafts one work order, after the result's checks and policy |
| [0032](0032-approvals-decided-by-a-person-on-what-is-current.md) | Approvals decided only by a person, rechecked on the current proposal and snapshot, and failing closed |
| [0033](0033-separation-of-duties-at-decision-time.md) | Separation of duties at decision time: nobody decides what they had a hand in, or by their own change since the request |
| [0034](0034-stale-evidence-rules-and-new-versions.md) | Stale evidence by versioned rules, shown at approval, and re-evaluated as a new snapshot and proposal version |
| [0035](0035-approval-policy-changes-need-a-second-administrator.md) | Changes to who may approve wait for a second administrator, or a Platform Administrator where there is none |
| [0036](0036-step-14-a-decision-resumes-the-case-in-a-run-of-its-own.md) | A person's decision resumes the case's investigation from its checkpoint, in a run of its own, and moves the case |
| [0037](0037-notifications-from-events-by-tenant-rules-with-email-recorded.md) | Notifications from events, by tenant rules, in the app and by recorded email, with identifiers only |
| [0038](0038-step-15-completed-work-verified-by-the-fault-rules.md) | Step 15: completed work verified by the fault rules after a window, and a person closes the case |
| [0039](0039-drift-by-the-cases-fault-figures-and-weather-by-policy.md) | Condition drift by the case's own fault figures, and weather by asking Policy again |
| [0040](0040-finding-reviews-recorded-and-shown-to-the-approver.md) | Finding reviews, recorded and shown to the approver, deciding nothing |
| [0041](0041-mcp-and-gateway-policies-shown-and-changed-by-pull-request.md) | MCP integrations and gateway policies, shown in the console and changed by pull request |
| [0042](0042-the-evaluation-service-keeps-the-record-and-the-verdict.md) | The Evaluation Service keeps the record and the verdict, and a runner does the runs |
| [0043](0043-seeded-variants-split-replays-and-locked-dataset-versions.md) | Seeded variants, one split a replay, and dataset versions locked by their hash |
| [0044](0044-an-evaluation-tenant-on-recorded-providers.md) | An evaluation tenant on recorded providers, and a daily live suite |
| [0045](0045-a-bulkhead-in-every-breaker-and-a-worker-limit.md) | A bulkhead in every breaker, and a limit on each service's gRPC workers |
| [0046](0046-claude-down-pauses-runs-and-they-resume-themselves.md) | Claude down pauses runs, and they resume by themselves; last known branding; dropped traces counted |
| [0047](0047-network-policies-generated-from-the-calls-made.md) | Network policies: default-deny in every namespace, generated from the calls each workload makes, and egress only to named endpoints |
| [0048](0048-each-tenant-turns-off-its-egress-paths.md) | Each tenant turns off its own egress paths, and every screen that depends on one says why |
| [0049](0049-autoscalers-on-cpu-and-round-robin-grpc.md) | Autoscalers on CPU for every stateless workload, and gRPC calls spread across replicas by round robin |
| [0050](0050-load-tests-measure-and-what-they-found.md) | Load tests that measure and record, and the four defects they found |
| [0051](0051-sizes-from-measurement-and-starts-that-finish.md) | Every workload sized from measurement, and starts given time to finish, which ended the restart storms |
| [0052](0052-alerts-routed-by-owner-and-severity.md) | Every SRS 10.3 alert, routed by owner and severity |
| [0053](0053-security-review-and-findings-register.md) | A threat model, a findings register, and an internal penetration test |
| [0054](0054-signed-images-checked-at-admission.md) | Signed images, checked at admission, from the cluster's own registry |
| [0055](0055-backups-verified-by-restoring-them.md) | Nightly backups, copied off the node, and verified by restoring them |
| [0056](0056-a-connection-budget-for-postgresql.md) | A connection budget for PostgreSQL, each login held to its share |
| [0057](0057-runbooks-linked-from-alerts-and-run.md) | Runbooks linked from every alert, and their checks run on the cluster |
| [0058](0058-data-stores-in-the-cluster-on-aks.md) | Redis, Qdrant and etcd in the cluster on AKS, their credentials in Key Vault |
| [0059](0059-keycloak-signs-in-to-postgresql-by-entra.md) | Keycloak signs in to Azure PostgreSQL by its Entra identity, with no password |
| [0060](0060-every-service-on-aks.md) | Every service on AKS, their secrets in Key Vault, the realm seeded on every run |
| [0061](0061-network-policies-on-aks.md) | Network policies on AKS, from the same calls as locally, with Azure's services as named endpoints and Advanced Container Networking Services for rules by DNS name |
| [0062](0062-apisix-behind-the-waf-on-aks.md) | APISIX and the console on AKS behind Application Gateway's WAF: an internal load balancer at App Gateway's backend address, the admin key in Key Vault, routes loaded on every deploy |
| [0063](0063-the-demo-seeded-on-aks.md) | The demo seeded on AKS: a Demo stage runs `make seed-demo`'s seed against the cluster, its SQL in the owning service's pod as that service, provider keys put in Key Vault only by name |
| [0064](0064-one-rule-on-each-servicebus-subscription.md) | One rule on each Service Bus subscription: the Bicep writes `subjects`, not `$Default`, and the deploy puts every subscription right and fails unless each has exactly its own |
| [0065](0065-the-smoke-test-and-full-flow-through-the-waf.md) | The smoke test and the full flow on Azure, through the WAF: a Flow stage after Prove, check SQL in the services' pods, secrets from Key Vault, signals from Azure Monitor |
| [0066](0066-images-scanned-and-signed-on-azure.md) | Every image scanned and signed on Azure: Trivy before the push, Key Vault signs each digest, the same policy controller on AKS reads the registry by Workload ID |
| [0067](0067-rolling-releases-and-rollback-on-aks.md) | Rolling releases with no downtime on AKS: migrations first, every Deployment rolled with a pause before each pod stops, and a broken Web BFF rolled back by itself, watched through the WAF |
