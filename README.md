# WindOps AI: AI-Assisted Fault Investigation for Renewable Assets

[![CI](https://github.com/wasif1024/windops-ai/actions/workflows/ci.yml/badge.svg)](https://github.com/wasif1024/windops-ai/actions/workflows/ci.yml)
[![CodeQL](https://github.com/wasif1024/windops-ai/actions/workflows/codeql.yml/badge.svg)](https://github.com/wasif1024/windops-ai/actions/workflows/codeql.yml)

**Agentic AI that investigates equipment faults and prepares maintenance for renewable energy operators,
built first for wind farms.** AI agents interpret operational complexity, deterministic services enforce the rules
that matter, and authorized people approve every high-impact action, for each tenant separately.

The platform is advisory only: it never issues turbine commands. It is a portfolio-grade reference system, built
to production standards and run on synthetic data from a seeded, physics-based turbine simulator.

**Status:** Phases 1 to 13 and 4A are complete, each closed by an exit gate proven on a real cluster. The platform
is **deployed and proven on Azure Kubernetes Service** by its Azure DevOps pipeline, and runs the same way on a
laptop ([evidence](docs/phases/phase-04a-exit-gate.md)).

**What it does today:**
- **Detects** faults with versioned rules, and opens one deduplicated case per fault, bound to an immutable, hashed
  evidence snapshot ([Phase 5](docs/phases/phase-05-exit-gate.md)).
- **Decides deterministically:** a Policy Service that fails closed, production impact calculated from real power
  curves, and weather taken only from a structured forecast ([Phase 6](docs/phases/phase-06-exit-gate.md)).
- **Grounds every answer:** permission-checked retrieval of cited passages, and redacted, logged web research,
  behind hardened MCP servers ([Phase 7](docs/phases/phase-07-exit-gate.md)).
- **Investigates with six agents on Claude Opus 5.5,** in durable LangGraph runs that survive a lost worker. Every
  fact cites what a tool returned, and every run is traced with secrets redacted
  ([Phase 8](docs/phases/phase-08-exit-gate.md)).
- **Plans maintenance:** an agent drafts the work order, checked against parts, the turbine and policy, and only a
  person can submit it. Every agent attempt to submit or reserve is refused, at five layers, and audited
  ([Phase 9](docs/phases/phase-09-exit-gate.md)).
- **Keeps the decision with a person:** only a manager with no hand in the work approves it, on the evidence they
  reviewed, and the case's workflow resumes from its checkpoint. Stale evidence, completed work verified by the fault
  rules, and notifications follow. A fault runs through to a closed case with 0 approval bypasses
  ([Phase 10](docs/phases/phase-10-exit-gate.md)).
- **Puts it all in one console:** investigations followed live, findings to accept or challenge, frozen evidence,
  the approval queue, the knowledge library, the audit trail, notifications and administration, for each role exactly
  its screens. Browser tests sign in as all 8 roles and cover every screen on a desktop and a phone
  ([Phase 11](docs/phases/phase-11-exit-gate.md)).
- **Measures the agents:** an Evaluation Service holds 130 versioned scenarios, split into train, validation and
  held-out sets, from fault diagnosis and planning to safety escalation, RBAC and a prompt-injection case for every
  tool that returns external content. Deterministic checks run first, and versioned LLM judges score only the runs
  that pass them. On the 54 held-out scenarios, structured output is 100% valid, with 0 unauthorized tool calls and
  0 approval bypasses. A daily suite tests the live weather and research providers, and a Responsible AI dashboard
  shows escalations, denials, overrides and unsupported claims. The gates that judge the model itself wait for one
  paid run at the end ([Phase 12](docs/phases/phase-12-exit-gate.md)).
- **Holds up under load:** every dependency has a breaker and a bulkhead, and every SRS 7.7 fault is injected and
  checked. Each namespace denies all traffic by default, and each tenant can turn off each path its data leaves by.
  Calls spread across replicas, stateless services autoscale, and load tests measure ingestion, investigations and
  every rate limit. Every workload is sized from measurement, and every alert reaches its owner
  ([Phase 13](docs/phases/phase-13-exit-gate.md)).
- **Ready to release:** a threat model and findings register with nothing critical, signed images only, nightly backups
  proven by restoring them, a runbook for every alert, and an AI governance pack. From no cluster, the SRS 11.4
  bootstrap builds, seeds and checks the whole platform in about 40 minutes, and every SRS 13.1 criterion is
  accepted ([Phase 14](docs/phases/phase-14-exit-gate.md), [final acceptance](docs/phases/final-acceptance.md)).

<table>
  <tr>
    <td width="33%"><img src="docs/assets/industry/offshore-wind-farm.jpg" alt="An offshore wind farm, with rows of white turbines standing in calm blue water."></td>
    <td width="33%"><img src="docs/assets/industry/turbine-technician.jpg" alt="A technician in a helmet and safety harness inspecting equipment inside an open turbine nacelle, high above a forested valley."></td>
    <td width="33%"><img src="docs/assets/industry/control-room.jpg" alt="An operator at a desk in a wind farm control room, with monitoring dashboards on large screens and turbines visible outside at dusk."></td>
  </tr>
  <tr>
    <td align="center"><sub><b>The assets:</b> turbines and whole wind farms</sub></td>
    <td align="center"><sub><b>The field work:</b> inspection and maintenance</sub></td>
    <td align="center"><sub><b>The users:</b> control room operators</sub></td>
  </tr>
</table>

<sub>Illustrative images of the industry this project serves. None shows WindOps AI or its output.
The control room image is a concept illustration: its figures, safety certification label and screens are
not claims about this project, which holds no certifications.</sub>

## Architecture

[![WindOps AI on Azure Kubernetes Service, in the style of Azure's reference diagrams, with a marker on each pod: green for running on Azure today, amber for running locally and on Azure in Phase 15, grey for planned. Client apps reach Application Gateway with its WAF, then an internal load balancer, then the APISIX gateway pod, the ingress, in the windops-system namespace, with the React frontend, Web BFF, Identity, Authorization, Tenant and Keycloak pods. Web BFF calls the back-end services over gRPC: one pod per domain service in windops-application, from Asset and Telemetry to Audit and Evaluation, colored by whether it is a service, a deterministic decision or a human decision, and the Agent Runtime, which pod autoscaling adds replicas of. The windops-mcp namespace holds the agents' four MCP servers, and the utility services are Redis, Qdrant, the OpenTelemetry Collector, the managed Prometheus agent, the Key Vault CSI driver and cert-manager. The back end uses Azure Database for PostgreSQL, a database and Entra login per service, and Azure Service Bus. Azure Pipelines pushes images to Azure Container Registry, which the cluster pulls from, and applies the Kustomize manifests. Dev/Ops and the cluster use Microsoft Entra ID for role-based access control and Workload ID; the Collector and Prometheus agent send to Azure Monitor, and the CSI driver reads Azure Key Vault.](docs/assets/kubernetes-on-azure.png)](docs/assets/kubernetes-on-azure.png)

<sub>A request comes in through Application Gateway's WAF to the APISIX gateway, the only way into the cluster.
Each service runs as its own pod, in a namespace by role, and reaches managed Azure services with its own Entra
identity and no stored secret. The markers show what runs where today: **green**, on Azure, deployed and proven
by the pipeline; **amber**, running locally and on Azure with the full deployment in Phase 15; **grey**, planned.
They are worked out from the code, so the picture cannot drift. Select it for full size. The
[architecture document](docs/architecture.md) has the detailed diagrams: every service, the security controls on each
hop, and the staging deployment's resource groups.</sub>

### Key decisions

| Concern | Decision |
| --- | --- |
| Entry | Apache APISIX is the only way into the cluster: TLS, OIDC token checks, CORS allowlists and per-route rate limits. Devices use a separate route with their own credentials. On Azure, Application Gateway's WAF stands in front of it |
| Identity and access | Keycloak for sign-in, with MFA for administrators. Eight roles, scoped to a tenant, wind farm or turbine; the Authorization Service decides every action and denies by default |
| Service communication | 23 services, each with its own image, contracts and data. Synchronous calls use gRPC with versioned Protobuf, mutual TLS, a signed identity and a deadline |
| Events | Published through a transactional outbox in each service, so a change and its event commit together. NATS JetStream locally and Azure Service Bus on Azure, behind one interface and chosen by `WINDOPS_ENVIRONMENT`. Failed messages go to dead letters |
| Data | PostgreSQL with one database and login per service, and forced row-level security on every tenant table. Telemetry is partitioned by day (ADR 0003). Redis for cache and rate limits, Qdrant for vector search |
| Agents | LangGraph and Claude. Agents reach services only through authenticated, schema-validated MCP servers with per-agent allowlists, and can draft but never approve |
| Resilience | A circuit breaker per caller and dependency, bounded retries for idempotent calls only, and a documented fallback for every dependency (ADR 0004) |
| Observability | Locally, OpenTelemetry traces in Tempo, metrics in Prometheus with Alertmanager, logs through Fluent Bit to Loki, and Grafana dashboards. On Azure, the same signals go to Application Insights, Log Analytics, managed Prometheus and Managed Grafana |
| Deployment | Kubernetes with Kustomize overlays and Cilium networking. Minikube locally (ADR 0001); AKS on Azure, with Entra Workload ID and Key Vault in place of stored secrets (ADR 0006) |

## Agent orchestration

![Animated walkthrough of the ten stages of an investigation. A deterministic rule detects a gearbox fault and the Investigation Service opens a case with an immutable evidence snapshot. The Supervisor delegates to five specialist agents, which reach services through MCP tools. The result is validated and checked by the Policy Service, a draft work order waits in pending review, an authorized human decides, and the decision is audited.](docs/assets/agent-orchestration.gif)

An investigation from detection to decision, as specified in [SRS section 5.4](docs/srs.md#54-workflow). A
deterministic rule raises the fault; the Supervisor delegates to five specialist agents, each limited to its own
allowlisted tools; the Policy Service checks the result; the Maintenance Planner drafts the work order; and a person
approves or rejects it. The animation is an illustration, not a recording. All of it runs today, through to the work
verified after it is done.

## The console today

[![The WindOps AI operations console, captured from the running platform, each screen as the role that uses it. Eight desktop screens in browser frames, numbered as one journey from a fault to an audited decision: Dogger East T01's detail page with live charts of power and wind speed; the Alarm console with three standing alarms, most severe first; an investigation's agent team at work, followed live; its findings, each cited, for a Reliability Engineer to accept or challenge; the frozen evidence the run rested on, its hashes checked again; the Maintenance Planner agent's draft work order, validated against parts, the turbine and policy; a Maintenance Manager's review of a submitted work order, to approve or reject; and the audit explorer, its hash chain checked intact. Below them, the console around the journey: the Fleet overview, the Maintenance planner, the Knowledge library's cited search, and Administration's role permissions. Beside them, the investigation's findings on a phone.](docs/assets/console-tour.png)](docs/assets/console-tour.png)

The operations console as it runs now, against the simulator's live demo fleet, each screen captured as the role
that uses it. All the data is synthetic. For the picture, `make readme-screens` adds, and then removes:
- a person for each role shown, deleted afterwards;
- three alarms, sent through the turbines' device route, as their controllers would send them;
- a parts catalogue with stock;
- an active gearbox case, with a planner's own work orders, one of them submitted for approval;
- the agent's draft, made through the Maintenance Planner agent's own MCP tool and token. Its plan was written for
  the picture, not by a model;
- an investigation the engineer starts from the screen. It is rehearsed: the real agent team on a scripted model, so
  nothing reaches Claude, and its findings are the rehearsal's placeholders. A run on Claude replaces them once every
  phase is done.

| Screen | Role | What it shows |
| --- | --- | --- |
| [Fleet overview](docs/assets/screens/fleet-overview.png) | Planner | Every wind farm and turbine, with its status, latest power and wind, and how fresh the reading is |
| [Turbine detail](docs/assets/screens/turbine-detail.png) | Planner | The model, the latest readings, and live charts over 5, 15 or 60 minutes, with suspect readings marked |
| [Alarm console](docs/assets/screens/alarm-console.png) | Planner | Every alarm the user may see, most severe and newest first, with where its severity came from |
| [An investigation, live](docs/assets/screens/investigation-live.png) | Engineer | The agent team's progress, step by step, as it runs |
| [Findings and timeline](docs/assets/screens/investigation.png) | Engineer | Each finding with what it cites and its confidence, to accept or challenge, and the case's history |
| [Evidence viewer](docs/assets/screens/evidence.png) | Engineer | The frozen snapshot the run rested on, its data quality, and its hashes checked again |
| [Knowledge library](docs/assets/screens/knowledge-library.png) | Engineer | Manuals, bulletins and procedures by revision, and a search that answers with cited passages |
| [Maintenance planner](docs/assets/screens/maintenance-planner.png) | Planner | Work orders by status, an agent's draft marked, and a new draft for an active case |
| [An agent's draft](docs/assets/screens/work-order.png) | Planner | Its plan, each part's availability, its validation and policy outcome, and what a person may do next |
| [Parts lookup](docs/assets/screens/parts-lookup.png) | Planner | The parts that fit a turbine, with stock in its wind farm's store |
| [Approval queue](docs/assets/screens/approval-queue.png) | Manager | Submitted work orders waiting for a decision, and who may decide each |
| [A person decides](docs/assets/screens/approval.png) | Manager | The plan, its validation and history, approved or rejected with the rules it was held to |
| [Audit explorer](docs/assets/screens/audit-explorer.png) | Auditor | The tamper-evident trail, filtered by actor, resource or outcome, its hash chain checked |
| [Administration](docs/assets/screens/administration.png) | Administrator | Users, each role's permissions, approval policy, change review, access denials, MCP and gateway policies, branding |
| [On a phone](docs/assets/screens/phone-investigation.png) | Engineer | The investigation's findings at phone size |
| [A draft on a phone](docs/assets/screens/phone-work-order.png) | Planner | The agent's draft at phone size: every screen works from 360 pixels wide |

`make frontend-check` signs in as each of the 8 roles in a real browser and checks that its menu holds exactly its
screens. Then `make browser-coverage-check` passes only when every screen in the specification has a passing journey
on a desktop and on a phone ([Phase 11](docs/phases/phase-11-exit-gate.md)).

## Design principles

| Principle | What it means in the system |
| --- | --- |
| **Agents recommend, they never decide** | Agents investigate and draft. The Policy Service, the Approval Service and authorized people make every decision that matters |
| **Deterministic where it counts** | Fault detection, production impact and policy checks are versioned rules with tests, not model output |
| **Evidence before conclusions** | Every investigation works from an immutable evidence snapshot, and every claim must cite its source |
| **Tenant isolation by construction** | The tenant comes from a verified identity, never a request field, and the database enforces it with row-level security |
| **Fail safe, and visibly** | Each dependency has a defined failure behavior: refuse, pause or continue, behind a circuit breaker (ADR 0004) |
| **Observable end to end** | Every request carries one trace ID through logs, metrics and traces, from the gateway to the database |

## AI governance

The design is mapped to four AI governance sources: [ISO/IEC 42001](https://www.iso.org/standard/42001), the
[NIST AI RMF](https://nvlpubs.nist.gov/nistpubs/ai/NIST.AI.100-1.pdf), the NCA's
[AI Cybersecurity Guidelines](https://istitlaa.scbc.gov.sa/en/Security/nca/AICG/Pages/default.aspx) and SDAIA's
[AI ethics principles and the PDPL](https://sdaia.gov.sa/en/SDAIA/about/Pages/RegulationsAndPolicies.aspx). Each
control is marked from the implementation tracker: in place, planned with its module, or proposed and not yet planned.

[![The AI governance crosswalk. Ten themes, from governance and accountability to fairness, each with what ISO/IEC 42001, the NIST AI RMF, the NCA's AI Cybersecurity Guidelines and SDAIA call it, and the WindOps AI controls that answer it. Green marks a control in place, such as row-level tenant isolation, immutable evidence and fail-closed policy rules. Green also marks agents that can only draft, proven at Phase 9's gate. Amber marks a planned one with its module, such as separation of duties, the AI governance pack with its risk register, system cards and incident runbook (M14.6), and the PDPL data map (M15.10).](docs/assets/ai-governance.png)](docs/assets/ai-governance.png)

It is an alignment for review, not a certification. [AI governance](docs/ai-governance.md) explains each row, the
status of each source, and what is still missing.

## Running on Azure

WindOps AI follows Azure's [advanced AKS microservices architecture](https://learn.microsoft.com/en-us/azure/architecture/reference-architectures/containers/aks-microservices/aks-microservices-advanced),
and runs the same platform on a laptop. Each service keeps its code, and `WINDOPS_ENVIRONMENT` chooses the back ends
behind it ([ADR 0006](docs/adr/0006-azure-aligned-platform-services.md)):

| Concern | Locally (`local`, `ci`) | On Azure (`dev`, `staging`, `live`) |
| --- | --- | --- |
| Cluster | Minikube with Cilium | AKS with Azure CNI Overlay, powered by Cilium |
| Way in | APISIX | Application Gateway WAF v2, then APISIX |
| Events | NATS JetStream | Azure Service Bus: topics, filtered subscriptions and dead-letter queues |
| Database | PostgreSQL pod, a password per service | Azure Database for PostgreSQL, Entra sign-in with no password |
| Secrets | Kubernetes Secrets | Key Vault, through Entra Workload ID and the Secrets Store CSI driver |
| Images | Built into Minikube | Azure Container Registry |
| Monitoring | Prometheus, Loki, Tempo and Grafana | Managed Prometheus, Log Analytics, Application Insights and Managed Grafana |

### Proven on Azure

On 2026-11-12 the pipeline deployed the `staging` environment in Sweden Central from the Bicep, put the services that
need only Azure's services on AKS, proved them, and removed the compute
([evidence](docs/phases/phase-04a-exit-gate.md)):

| Proven | How |
| --- | --- |
| Events on Azure Service Bus | The same five-scenario contract NATS passes, signed in with Entra and no keys |
| PostgreSQL with no password | Each service's migrations signed in as its own Entra identity, made by a Job running as the server's Entra administrator |
| Secrets from Key Vault | Every service read its Secrets through the CSI driver, and no pod was given a password |
| Our own service security | cert-manager issued certificates from the CA kept in Key Vault, and services called each other over mutual TLS with a signed identity |
| Azure Monitor | One trace followed a request across two services in Application Insights, and container logs reached Log Analytics |

### Cost

The [Azure deployment plan](docs/azure-plan.md) sizes and prices every resource. The compute exists only while it is
used:

| Profile | What runs | Cost |
| --- | --- | --- |
| Idle | The data resource group: Service Bus, PostgreSQL storage, Key Vault, the registry and monitoring | about $20 a month |
| **Proof run** | The pipeline deploys, proves and removes the compute: about two hours | **about $2.50 a run** |
| Demo | The compute for about 60 hours a month | about $98 a month |
| Always on | Everything, all month | about $938 a month |

## CI/CD

**GitHub Actions checks** every pull request and every merge to `main`. **Azure Pipelines deploys** what is merged.
Pull requests never deploy, and the deploy never runs unchecked code.

```text
pull request ──► GitHub Actions: check, frontend, dependency-audit, image-scan, secrets, CodeQL, pr-status
      │
   merge to main (by the maintainer)
      │
      ▼
Azure Pipelines ──► Validate ──► approval ──► Deploy ──► Platform ──► Prove ──► Remove compute
                    what-if,     you agree    the Bicep  services    Workload   always: back to
                    quota (free) to the cost  on Azure   on AKS      ID, traces about $20 a month
```

The pipeline signs in to Azure by workload identity federation, so no password or key is stored, and its identity
may grant only the roles the Bicep uses. Remove compute runs even when a stage fails or the run is cancelled, and
a nightly pipeline stops PostgreSQL when no cluster uses it. [Deploying with Azure DevOps](docs/azure-devops.md)
explains each stage, what Prove checks, how to read a deleted cluster's logs with `make azure-logs`, and the one-time
setup.

### What every pull request must pass

[.github/workflows](.github/workflows) holds three workflows. Every action is pinned to a commit, and each job gets
only read access unless it needs more.

| Job | What it proves |
| --- | --- |
| `check` | `make check`: lint, formatting, types, tests, contracts and generated files match the code |
| `frontend` | The web app's lint, types, tests and build, and `npm audit` |
| `dependency-audit` | No Python dependency has a known vulnerability |
| `image-scan` | A service built from the scaffold has no fixable high or critical CVE (Trivy) |
| `secrets` | Gitleaks finds no secret in the history |
| `codeql` | CodeQL's security analysis of the Python, also weekly |
| `pr-status` | The pull request's status label, and that it is ready to merge |

## Project status

| Phase | State |
| --- | --- |
| 1. Platform foundation | Done, [exit gate](docs/phases/phase-01-exit-gate.md) |
| 2. Data and events | Done, [exit gate](docs/phases/phase-02-exit-gate.md) |
| 3. Identity and tenancy | Done, with a sweep of every route and 17 checks at its gate |
| 4A. Azure alignment | Done, [deployed and proven on Azure](docs/phases/phase-04a-exit-gate.md) |
| 4. Assets and telemetry | Done, [exit gate](docs/phases/phase-04-exit-gate.md) |
| 5. Alarms, detection and cases | Done, [exit gate](docs/phases/phase-05-exit-gate.md) |
| 6. Deterministic decisions | Done, [exit gate](docs/phases/phase-06-exit-gate.md) |
| 7. Knowledge and external intelligence | Done, [exit gate](docs/phases/phase-07-exit-gate.md) |
| 8. Agent workflow | Done, [exit gate](docs/phases/phase-08-exit-gate.md): one investigation on Claude, $4.09 |
| 9. Maintenance and inventory | Done, [exit gate](docs/phases/phase-09-exit-gate.md): agents draft, and never submit or reserve |
| 10. Approval and closure | Done, [exit gate](docs/phases/phase-10-exit-gate.md): a fault to verification, with 0 approval bypasses |
| 11. Frontend completion | Done, [exit gate](docs/phases/phase-11-exit-gate.md): every screen, as each of 8 roles, on a desktop and a phone |
| 12. Full evaluation | Done, [exit gate](docs/phases/phase-12-exit-gate.md): 54 held-out scenarios rehearsed, the paid model-judged gates after all phases |
| 13. Resilience and scale | Done, [exit gate](docs/phases/phase-13-exit-gate.md): every breaker test passes, services scale independently, and capacity is measured |
| 14. Hardening and release | Done, [exit gate](docs/phases/phase-14-exit-gate.md): no critical findings, and a clean `make` bootstrap passes the smoke and end-to-end tests; [final acceptance](docs/phases/final-acceptance.md) of every SRS 13.1 criterion |

| Running today | |
| --- | --- |
| Edge | API Gateway, Web BFF and the React frontend, with Keycloak sign-in and MFA, and every console screen: fleet, alarms, investigations and evidence, impact and weather, knowledge, maintenance and parts, approvals, audit, notifications and administration |
| Identity and tenancy | Identity, Authorization and Tenant services, with tenant branding and administration consoles |
| Operations | Asset Service with synthetic demo fleets, and Telemetry Service with authenticated device ingestion, fed live by the simulator's 13 devices |
| Faults and decisions | Alarm, Fault Detection and Investigation services: controller alarms, versioned fault rules, and one deduplicated case per fault, bound to immutable evidence. The Policy Service judges proposals against versioned rules, and fails closed, the Production Impact Service prices them, with a range for every figure, and the Weather Service gives each site's forecast, with its provenance and age |
| Knowledge | Knowledge Service: checked uploads of manuals, bulletins and procedures, their metadata from their own headers, and passages indexed with OpenAI embeddings in Qdrant, only up to each tenant's allowed classification. Search returns cited passages of current revisions, each checked against the caller's permissions first |
| External intelligence | External Intelligence Service: Tavily web research with generic queries only, every source recorded and flagged when stale, undated, low-confidence or conflicting, within each tenant's policy and quotas |
| Agents | Agent Runtime: six agents on Claude Opus 5.5, in durable, checkpointed LangGraph runs with per-agent tokens and allowlists, structured and cited results, redacted LangSmith traces, and registered Sandbox tasks. Investigation starts a run for each case, and follows it live to pending review |
| Maintenance | Maintenance Service: work orders validated against the plan, the turbine, its parts and policy, drafted by a person or an agent, and submitted only by a person. Inventory Service: parts, compatibility, stock and reservations, changed or reserved only by a person |
| Approval and closure | Approval Service: only a person decides, never someone who had a hand in the work, on the current proposal and evidence, and a decision that cannot be rechecked fails closed. Versioned rules mark stale evidence, the workflow resumes from its checkpoint, the Notification Service tells the right people, and completed work is verified by the fault rules |
| Evaluation | Evaluation Service: 130 versioned scenarios with locked dataset hashes, deterministic checks then versioned LLM judges, `make eval` deciding the SRS 10.7 gates, a daily live suite, and the Responsible AI dashboard |
| Platform | Audit Service, with a tamper-evident trail, plus PostgreSQL, Redis, Qdrant, NATS JetStream and the full observability stack |
| On Azure | Asset, Audit, Authorization and Tenant on AKS, with Service Bus, Azure Database for PostgreSQL, Key Vault and Azure Monitor |

The [implementation tracker](docs/phases/README.md) lists every phase and module, and what is finished.

## Getting started

### Prerequisites

Docker Desktop, Minikube, kubectl, [uv](https://docs.astral.sh/uv/), [Buf](https://buf.build/docs/installation/),
Node.js 24 and Make. `make dev` checks for each and explains how to install anything missing.

### Run the platform locally

One command runs the backend and the frontend together:

```bash
make dev                       # or scripts/dev/dev.sh
scripts/dev/dev.sh --rebuild   # after pulling backend changes
scripts/dev/dev.sh --trust-ca  # macOS, once: trust the cluster's local CA in the browser
```

It installs the locked Python packages and the frontend's dependencies when they are missing or out of date, starts
the Minikube cluster, and on the first run deploys every workload and seeds the demo tenants, users and assets.
`make seed-demo` adds the documents and a recorded fault case in each demo tenant, and `make smoke-test` checks the
whole platform in seconds. Then it serves:

| Address | What it is |
| --- | --- |
| http://localhost:5173/?tenant=north-sea | The frontend with live reload |
| https://localhost:9443/?tenant=north-sea | The frontend as deployed in the cluster |

Sign-in goes to Keycloak through the gateway, with a certificate from the cluster's own CA. Without `--trust-ca`, the
browser warns once. `make demo-logins` shows the demo users' passwords, and administrators set up an authenticator
app at first sign-in. Ctrl+C stops both servers and leaves the cluster running; `make cluster-stop` frees its
memory. [infrastructure/minikube](infrastructure/minikube/README.md) covers the cluster in detail.

### Develop and verify

```bash
make install   # install the locked development tools
make check     # lint, formatting, type checks, contract checks and tests
make service NAME=example-service   # create a service from the template
make help      # list every command, including the cluster checks
```

Every pull request must pass lint, type checks, tests, CodeQL, a dependency audit, and secret and image scans.
The [coding standards](docs/coding-standards.md) set the merge rules.

### Settings and provider keys

Every value that differs between environments is a setting, so changing one never needs a code change.
[.env.example](.env.example) lists them all with local defaults. `make dev` copies it to `.env` on the first run and
adds new settings later, keeping your values. Git ignores `.env`, and images never contain it.

| Setting | Purpose |
| --- | --- |
| `WINDOPS_PUBLIC_URL` | The gateway's public address, used by Keycloak, token issuers and the browser |
| `WINDOPS_ALLOWED_ORIGINS` | Other browser origins allowed to call the API and sign in, such as the dev server |
| `WINDOPS_KEYCLOAK_REALM`, `WINDOPS_OIDC_AUDIENCE`, `WINDOPS_WEB_CLIENT_ID` | The Keycloak realm, the API's token audience and the browser's client |
| `WINDOPS_ENVIRONMENT`, `WINDOPS_VERSION`, `WINDOPS_LOG_LEVEL` | The release, as logs and traces report it |
| `WINDOPS_*_ADDRESS`, `WINDOPS_OTLP_ENDPOINT`, `WINDOPS_KEYCLOAK_INTERNAL_URL` | Addresses inside the cluster |
| `WINDOPS_KUBE_CONTEXT`, `WINDOPS_DEV_PORT` | Local machine only: the kubectl context and the dev server's port |

After a change, run `make config`. It loads the settings into the `windops-settings` ConfigMap that every workload
reads, and restarts them. Changes to the public address or origins also need `make gateway-routes` and
`make identity-seed`; `make dev` runs both. Settings resolve from the process environment first, then `.env`, then
`.env.example`, so CI and the Azure pipeline set the same names as pipeline variables. On Azure, secrets come from
Key Vault, never from settings.

A setting is never a secret: `make config` refuses any name ending in `_KEY`, `_SECRET`, `_PASSWORD` or `_TOKEN`.
Generated credentials live in Kubernetes Secrets (`make secrets`). Security rules, such as TLS verification, the
Content Security Policy and the SRS rate limits, are not settings, so no value can turn them off. Provider keys stay
blank until a module needs one; add yours to `.env`, and never paste a real key into an issue, pull request or
`.env.example`.

## Documentation

| Document | What it covers |
| --- | --- |
| [Software requirements (SRS v1.1)](docs/srs.md) | Scope, fixed decisions, requirement IDs and acceptance criteria. The source of truth |
| [Implementation tracker](docs/phases/README.md) | Every phase and its modules, with progress and exit gates |
| [Phase 4 evidence](docs/phases/phase-04-exit-gate.md) | A seeded fault streamed into storage, every label matched to its ground truth, and every Phase 4 check |
| [Phase 4A evidence](docs/phases/phase-04a-exit-gate.md) | The platform deployed and proven on Azure, and the phase gates run again on Cilium |
| [Phase 5 evidence](docs/phases/phase-05-exit-gate.md) | A seeded fault detected by a versioned rule, opened as one deduplicated case with immutable evidence |
| [Phase 6 evidence](docs/phases/phase-06-exit-gate.md) | Every boundary test passing 100%, and a missing weather input failing closed each way it can go missing |
| [Architecture](docs/architecture.md) | How a request flows, and the detailed diagrams of every service, control and Azure resource |
| [Microservices](docs/microservices.md) and [service map](docs/service-map.md) | Every service's calls and events, and its behavior when a dependency fails |
| [gRPC contracts](docs/grpc-contracts.md) and [events](docs/events.md) | Versioning, breaking changes, subjects, dead letters and alerts |
| [Security](docs/security.md) and [roles and permissions](docs/rbac.md) | Identities, tenants, data protection and the API, and who may do what |
| [AI governance](docs/ai-governance.md) | How the design aligns with ISO/IEC 42001, the NIST AI RMF, the NCA's AI guidelines and SDAIA, and what is missing |
| [AI governance pack](docs/governance/README.md) | The AI policy, risk register, impact assessments, system cards, Statement of Applicability, incident runbook and audit cycle |
| [Observability](docs/observability.md) | Data flow, dashboards, alerts and retention |
| [Deployment](docs/deployment.md) | Bootstrapping and running on Kubernetes |
| [Runbooks](docs/runbooks/README.md) | What to do for every alert, and the operating and recovery procedures |
| [Backup and restore](docs/backup-and-restore.md) | What a backup holds, how to restore it, and how restores are proven |
| [Azure deployment plan](docs/azure-plan.md) | Every Azure resource with its size and monthly price, and how to stop paying for it |
| [Deploying with Azure DevOps](docs/azure-devops.md) | The pipeline that deploys and proves staging, and its one-time setup |
| [Coding standards](docs/coding-standards.md) | Naming, commits, pull requests, merge rules and automated enforcement |

### Architecture decision records

| ADR | Decision |
| --- | --- |
| [0001](docs/adr/0001-local-minikube-profile.md) | A local Minikube profile that runs every workload on a 16 GB laptop |
| [0002](docs/adr/0002-trace-storage-and-kube-state-metrics.md) | Tempo for trace storage, and kube-state-metrics |
| [0003](docs/adr/0003-postgresql-without-timescaledb.md) | PostgreSQL without TimescaleDB, and the local and production database designs |
| [0004](docs/adr/0004-failure-behavior-for-every-dependency.md) | A defined failure behavior for every dependency |
| [0005](docs/adr/0005-azure-deployment-as-the-final-phase.md) | Azure deployment as the final phase, and the services it uses |
| [0006](docs/adr/0006-azure-aligned-platform-services.md) | The platform aligned with Azure's reference architecture: Service Bus, Workload ID, Cilium and Azure Monitor |
| [0007](docs/adr/0007-alarms-arrive-through-the-device-route.md) | Alarms arrive through the device route, as `alarm.reported` events |
| [0008](docs/adr/0008-services-act-as-themselves-with-fixed-read-grants.md) | Services act as themselves, with fixed read-only grants |
| [0009](docs/adr/0009-policy-judges-a-proposal-on-facts-it-gathers.md) | Policy judges a proposal on facts it gathers itself, cost and downtime from Production Impact, and fails closed |
| [0010](docs/adr/0010-open-meteo-as-the-forecast-provider.md) | Open-Meteo as the forecast provider, on its free tier for non-commercial use |
| [0011](docs/adr/0011-openai-embeddings-through-the-adapter.md) | OpenAI `text-embedding-3-large` through the embedding adapter, and what each tenant lets it be sent |
| [0012](docs/adr/0012-document-permissions-and-current-revisions.md) | Who may read a document, which revision is current, and why a citation stays valid |
| [0013](docs/adr/0013-web-research-made-generic-and-advisory.md) | Web research made generic before it leaves, recorded and flagged, and advisory only |
| [0014](docs/adr/0014-mcp-tools-behind-per-call-tool-tokens.md) | MCP tools behind per-call tool tokens, schemas, limits, audit and untrusted-content wrapping |
| [0015](docs/adr/0015-agent-stack-vendor-checks.md) | Claude through LangChain and Deep Agents confirmed, Claude's data handling, and LangSmith Sandbox with its accepted egress gap |
| [0016](docs/adr/0016-agent-runs-as-leased-jobs-in-postgresql.md) | Agent runs as leased jobs in PostgreSQL: claimed with SKIP LOCKED, fenced by a lease token, taken over when a worker stops |
| [0017](docs/adr/0017-the-claude-policy-as-versioned-configuration.md) | The Claude policy as versioned configuration: models, effort, prices and budgets, every call metered per run |
| [0018](docs/adr/0018-the-investigation-graph-and-its-checkpoints.md) | The investigation graph: 13 nodes, checkpointed under the run's lease, no interrupts, pins checked on resume |
| [0019](docs/adr/0019-agent-identities-delegations-and-agent-tokens.md) | Agent identities: delegations, 120-second agent tokens from the Identity Service, and agents that only read and draft |
| [0020](docs/adr/0020-windops-mcp-and-agent-allowlists.md) | WindOps MCP for the platform's own records, and each agent's allowlist enforced where its tokens are minted |
| [0021](docs/adr/0021-the-agents-and-skills-on-deep-agents.md) | The six agents and six skills on restricted Deep Agents, every call through the Claude policy, rehearsed at no cost |
| [0022](docs/adr/0022-the-structured-result-checked-against-what-the-team-saw.md) | The structured result, checked against what the team's tools returned, with two repairs and a policy check |
| [0023](docs/adr/0023-agent-traces-redacted-before-export.md) | Agent traces in LangSmith, redacted in the client before export, sharing the run's correlation ID with the audit trail |
| [0024](docs/adr/0024-registered-tasks-in-langsmith-sandbox.md) | Registered analysis tasks in LangSmith Sandbox: input only, never code, held to their limits, with no credentials |
| [0025](docs/adr/0025-investigations-started-and-followed-by-their-case-owner.md) | Investigations started and followed by their case's owner, streamed as numbered, resumable events |
| [0026](docs/adr/0026-the-first-regression-set-and-agent-dashboards.md) | The first regression set, replayed and scored deterministically, and the Agent and LLM Operations dashboards |
| [0027](docs/adr/0027-dry-runs-against-a-stand-in-claude-api.md) | Dry runs against a stand-in Claude API before any is paid for, and keepalive on every gRPC connection |
| [0028](docs/adr/0028-agents-read-the-frozen-telemetry-summarized.md) | Agents read the frozen telemetry, summarized per metric by the service that owns it, each figure citable |
| [0029](docs/adr/0029-work-orders-drafted-by-anyone-submitted-by-a-person.md) | Work orders drafted by people or agents, validated, and submitted only by a person |
| [0030](docs/adr/0030-parts-checked-by-anyone-reserved-by-a-person.md) | Spare parts checked by anyone, agents included, and stock changed or reserved only by a person |
| [0031](docs/adr/0031-step-12-the-planner-drafts-after-policy.md) | Step 12: the Maintenance Planner proposes and drafts one work order, after the result's checks and policy |
| [0032](docs/adr/0032-approvals-decided-by-a-person-on-what-is-current.md) | Approvals decided only by a person, rechecked on the current proposal and snapshot, and failing closed |
| [0033](docs/adr/0033-separation-of-duties-at-decision-time.md) | Separation of duties at decision time: nobody decides what they had a hand in, or by their own change since the request |
| [0034](docs/adr/0034-stale-evidence-rules-and-new-versions.md) | Stale evidence by versioned rules, shown at approval, and re-evaluated as a new snapshot and proposal version |
| [0035](docs/adr/0035-approval-policy-changes-need-a-second-administrator.md) | Changes to who may approve wait for a second administrator, or a Platform Administrator where there is none |
| [0036](docs/adr/0036-step-14-a-decision-resumes-the-case-in-a-run-of-its-own.md) | A person's decision resumes the case's investigation from its checkpoint, in a run of its own, and moves the case |
| [0037](docs/adr/0037-notifications-from-events-by-tenant-rules-with-email-recorded.md) | Notifications from events, by tenant rules, in the app and by recorded email, with identifiers only |
| [0038](docs/adr/0038-step-15-completed-work-verified-by-the-fault-rules.md) | Step 15: completed work verified by the fault rules after a window, and a person closes the case |
| [0039](docs/adr/0039-drift-by-the-cases-fault-figures-and-weather-by-policy.md) | Condition drift by the case's own fault figures, and weather by asking Policy again |
| [0040](docs/adr/0040-finding-reviews-recorded-and-shown-to-the-approver.md) | Finding reviews, recorded and shown to the approver, deciding nothing |
| [0041](docs/adr/0041-mcp-and-gateway-policies-shown-and-changed-by-pull-request.md) | MCP integrations and gateway policies, shown in the console and changed by pull request |
| [0042](docs/adr/0042-the-evaluation-service-keeps-the-record-and-the-verdict.md) | The Evaluation Service keeps the record and the verdict, and a runner does the runs |
| [0043](docs/adr/0043-seeded-variants-split-replays-and-locked-dataset-versions.md) | Seeded variants, one split a replay, and dataset versions locked by their hash |
| [0044](docs/adr/0044-an-evaluation-tenant-on-recorded-providers.md) | An evaluation tenant on recorded providers, and a daily live suite |
| [0045](docs/adr/0045-a-bulkhead-in-every-breaker-and-a-worker-limit.md) | A bulkhead in every breaker, and a limit on each service's gRPC workers |
| [0046](docs/adr/0046-claude-down-pauses-runs-and-they-resume-themselves.md) | Claude down pauses runs, and they resume by themselves; last known branding; dropped traces counted |
| [0047](docs/adr/0047-network-policies-generated-from-the-calls-made.md) | Network policies: default-deny in every namespace, generated from the calls each workload makes, and egress only to named endpoints |
| [0048](docs/adr/0048-each-tenant-turns-off-its-egress-paths.md) | Each tenant turns off its own egress paths, and every screen that depends on one says why |
| [0049](docs/adr/0049-autoscalers-on-cpu-and-round-robin-grpc.md) | Autoscalers on CPU for every stateless workload, and gRPC calls spread across replicas by round robin |
| [0050](docs/adr/0050-load-tests-measure-and-what-they-found.md) | Load tests that measure and record, and the four defects they found |
| [0051](docs/adr/0051-sizes-from-measurement-and-starts-that-finish.md) | Every workload sized from measurement, and starts given time to finish, which ended the restart storms |
| [0052](docs/adr/0052-alerts-routed-by-owner-and-severity.md) | Every SRS 10.3 alert, routed by owner and severity |
| [0053](docs/adr/0053-security-review-and-findings-register.md) | A threat model, a findings register, and an internal penetration test |
| [0054](docs/adr/0054-signed-images-checked-at-admission.md) | Signed images, checked at admission, from the cluster's own registry |
| [0055](docs/adr/0055-backups-verified-by-restoring-them.md) | Nightly backups, copied off the node, and verified by restoring them |
| [0056](docs/adr/0056-a-connection-budget-for-postgresql.md) | A connection budget for PostgreSQL, each login held to its share |
| [0057](docs/adr/0057-runbooks-linked-from-alerts-and-run.md) | Runbooks linked from every alert, and their checks run on the cluster |

## Repository layout

| Path | Contents |
| --- | --- |
| `frontend/` | React and TypeScript application |
| `services/` | The 23 services, each with its own image, contracts and data boundary |
| `simulator/` | Seeded turbine physics, fault profiles, data problems and scenarios with ground truth |
| `mcp-servers/` | Agent-facing tool servers: Documentation, Tavily and Weather, and Filesystem and PostgreSQL for development only ([MCP integrations](docs/mcp-integrations.md)) |
| `agents/` | Supervisor and specialist agent definitions |
| `skills/` | Agent skills |
| `evaluations/` | Datasets, evaluators and regression runs |
| `shared/` | Protobuf contracts and cross-cutting libraries |
| `infrastructure/` | Kubernetes, Minikube, gateway, security and observability configuration |
| `docs/` | Requirements, design documents and architecture decision records |
| `tests/` | Cross-service tests |
| `scripts/` | The commands behind `make`, by role: setup, checks by phase, gates, dev tools and generators. See [scripts/README.md](scripts/README.md) |
