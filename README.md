<div align="center">

# WindOps AI

**Agentic AI that investigates wind turbine faults and prepares the maintenance,<br>with people in charge of every
decision.**

[![CI](https://github.com/wasif1024/windops-ai/actions/workflows/ci.yml/badge.svg)](https://github.com/wasif1024/windops-ai/actions/workflows/ci.yml)
[![CodeQL](https://github.com/wasif1024/windops-ai/actions/workflows/codeql.yml/badge.svg)](https://github.com/wasif1024/windops-ai/actions/workflows/codeql.yml)
[![License: Apache 2.0](https://img.shields.io/badge/license-Apache%202.0-blue.svg)](LICENSE)
![Python 3.13](https://img.shields.io/badge/python-3.13-3776AB?logo=python&logoColor=white)
![React 19](https://img.shields.io/badge/react-19-61DAFB?logo=react&logoColor=black)
![Kubernetes](https://img.shields.io/badge/kubernetes-Minikube%20%7C%20AKS-326CE5?logo=kubernetes&logoColor=white)
![Claude](https://img.shields.io/badge/agents-Claude%20%2B%20LangGraph-D97757)

[Demo](#demo) · [Features](#what-it-does) · [Architecture](#architecture) · [Getting started](#getting-started) ·
[Documentation](#documentation) · [Contributing](#contributing)

</div>

When a turbine starts to fail, a control room has to work out what is wrong, how urgent it is, what it will cost,
whether it is safe to climb, which parts are in stock, and who may approve the work. **WindOps AI does that
groundwork.** Deterministic rules detect the fault and freeze the evidence. A team of AI agents investigates it and
drafts a work order, citing every fact. Then policy rules and an authorized person decide. Each operator's data stays
in its own tenant.

> [!NOTE]
> WindOps AI is **advisory only**: it never sends a command to a turbine. It is an open-source reference platform,
> built and tested to production standards, and it runs on synthetic data from a seeded, physics-based turbine
> simulator. See [before production use](#before-production-use) for what a real deployment still needs.

## Demo

<div align="center">

[![The demo, playing: the live fleet, a turbine's readings and its alarm, an engineer starting an investigation and the agent team's live progress, the cited findings and the frozen evidence, the planner agent's draft work order and its policy check, a manager's approval queue, and the auditor's hash-chained trail.](docs/assets/demo-video.gif)](docs/assets/demo-video.mp4)

<sub>One gearbox fault in five steps and 94 seconds: the live fleet and its alarm, the agent team's investigation
and the frozen evidence, the agent's draft work order, a manager's decision and the audit trail. A label on screen
names each step and the role that acts in it. Recorded in a real browser against the running platform by
<code>make readme-video</code>, and edited by <code>make readme-demo</code>. The data is synthetic, and the agents run
rehearsed (the real team on a scripted model), so the findings are placeholders.
<a href="docs/assets/demo-video.mp4">Download the MP4</a> in full quality.</sub>

<br><br>

[![The operations console, eight screens in order, each captured from the running platform as the role that uses it: a turbine running hot, the alarm console, the agent team investigating, the cited findings, the frozen evidence, an agent's draft work order, a manager's decision and the audit trail.](docs/assets/readme/console.png)](docs/assets/readme/console.png)

<sub>The console, step by step, each screen captured from the running platform as the role that uses it.</sub>

</div>

## Contents

- [Highlights](#highlights) · [What it does](#what-it-does) · [How an investigation works](#how-an-investigation-works)
- [Architecture](#architecture) · [Trust and safety](#trust-and-safety) · [Quality and evaluation](#quality-and-evaluation)
- [The console](#the-console) · [Deployment](#deployment) · [Getting started](#getting-started)
- [Project status](#project-status) · [Before production use](#before-production-use) · [Documentation](#documentation)
- [Contributing](#contributing) · [Security](#security) · [License](#license)

## Highlights

- **Six AI agents on Claude**, a Supervisor and five specialists, in durable LangGraph runs that survive a lost
  worker. They reach the platform only through allowlisted MCP tools, and every claim cites what a tool returned.
- **Agents recommend, people decide.** An agent can draft a work order. Only a person can submit it or reserve
  parts, and only an eligible manager who had no hand in the work can approve it. This is enforced at five layers,
  and every attempt to get round it is refused and audited.
- **Deterministic where it counts.** Fault detection, policy, production impact and weather limits are versioned
  rules with boundary tests, not model output, and they fail closed.
- **23 microservices**, each with its own database, gRPC contracts and mutual TLS, plus six MCP servers, a React
  console and an API gateway, all on Kubernetes.
- **Multi-tenant by construction.** The tenant comes from a verified identity, and PostgreSQL enforces row-level
  security on every tenant table. Attacks across tenants are tested on every data path.
- **Measured, not assumed.** 130 versioned evaluation scenarios, fault injection for every dependency, load tests,
  and a gate at the end of every phase, run on a real cluster.
- **Built from nothing in about 40 minutes.** On a laptop, `make` builds, signs, deploys, seeds and checks the whole
  platform. On Azure, one approved pipeline run deploys 30 workloads (the gateway, the console, the services, the
  agent runtime and the MCP servers), Keycloak and the data stores onto AKS behind a WAF, proves them, and removes
  the compute.

## What it does

| Capability | What happens |
| --- | --- |
| **Live telemetry** | 13 simulated turbines stream power, wind, temperatures and vibration through an authenticated device route. Every sample carries a quality label, so delayed, missing and out-of-order data is marked, not hidden |
| **Fault detection** | Versioned rules find faults in the telemetry, proven against the simulator's hidden ground truth. Controller alarms arrive alongside them |
| **One case per fault** | Detections join one deduplicated case, bound to an evidence snapshot that is hashed and that the database refuses to change or delete |
| **AI investigation** | The Supervisor hands work to a SCADA Analyst, a Reliability Engineer, a Safety and Procedure Researcher, a Production Impact analyst and a Maintenance Planner. Their result is a structured, cited report, checked against what their tools actually returned |
| **Grounded answers** | Manuals, bulletins and procedures are searched with permission checks first, and return cited passages of the current revision. Web research is made generic before it leaves, and every source is recorded and flagged when it is stale or conflicting |
| **Deterministic decisions** | The Policy Service judges each proposal against versioned rules. Production Impact prices it from real power curves, with a range for every figure. Work at height is judged on a structured wind forecast |
| **Maintenance planning** | An agent drafts the work order. It is validated against the turbine, the parts and their stock, and policy. A person reviews, edits and submits it |
| **Human approval** | Only an eligible person approves, on the evidence and proposal they saw. Stale evidence is caught by versioned rules, and approval waits for a fresh snapshot |
| **Closure** | A decision resumes the investigation from its checkpoint. Completed work is verified against the fault rules after a window, and a person closes or reopens the case |
| **Notifications and audit** | The right people are told at each step. Every action, by a person, a service or an agent, lands in a hash-chained, append-only audit trail |
| **Administration** | Users, roles and scoped permissions, MFA, tenant branding, approval policy changes that need a second administrator, and each tenant's switches for every path its data leaves by |

## How an investigation works

<div align="center">

[![From a turbine alarm to an approved repair, in three lanes by who acts: deterministic rules detect the fault and open a case with frozen evidence; the AI agents investigate; rules check the proposal; an agent drafts the work order; an engineer reviews and a planner submits; an eligible manager approves; the fault rules verify the fix. Every step is recorded in a hash-chained audit trail.](docs/assets/readme/overview.png)](docs/assets/readme/overview.png)

</div>

1. A **versioned rule** detects the fault, and the Investigation Service opens a case with **frozen, hashed evidence**.
2. The **Supervisor** plans the investigation and hands work to the **specialist agents**. Each can use only its own
   allowlisted tools, with a short-lived token minted for that agent.
3. Their findings are assembled into a **structured result**. Each claim must cite evidence a tool returned, or the
   result is repaired or rejected.
4. The **Policy Service** checks the proposal, and escalates critical cases and low confidence whatever the model says.
5. The **Maintenance Planner** drafts a work order. The case waits for a person.
6. An **engineer** reviews the findings, a **planner** submits the work, and an **eligible manager** approves or rejects it.
7. The work is done, **verified by the fault rules**, and the case is closed. Every step is audited and traced.

<div align="center">

![One investigation, animated in eight steps: telemetry breaks a fault rule and a case opens; the Supervisor plans; four specialist agents call their own MCP tools in parallel; their cited findings return; the Policy Service decides escalation; the Maintenance Planner agent drafts a work order through WindOps MCP; a person submits and an eligible manager approves; and every step lands in the audit trail.](docs/assets/readme/investigation.gif)

<sub>One investigation, step by step. Each agent's tools in the animation are read from its allowlist in
<code>agents/</code>; <code>make readme-art</code> draws it again.</sub>

</div>

## Architecture

<div align="center">

[![The WindOps AI architecture, namespace by namespace. Operators and turbines come in through the WAF on Azure to the APISIX gateway in windops-system, with Keycloak, the React console, Web BFF and the identity, authorization and tenant services. In windops-application, the Agent Runtime's Supervisor and five specialist agents reach the platform only through the four MCP servers in windops-mcp. Claude, OpenAI, Tavily, Open-Meteo, LangSmith and email are external, each through a breaker. The domain services are grouped as operations, knowledge and research, deterministic checks, maintenance, record and notify, and agent support. Events go through NATS JetStream locally or Azure Service Bus; PostgreSQL, Redis and Qdrant hold the data; OpenTelemetry carries one trace ID everywhere.](docs/assets/readme/architecture.png)](docs/assets/readme/architecture.png)

</div>

Every request enters through the **APISIX gateway**, the only way into the cluster. The **Web BFF** serves the React
console and calls the services over **gRPC**, with mutual TLS, a signed identity and a deadline on every call. Each
service owns its data and publishes events through a **transactional outbox**. The **Agent Runtime** runs the agents
as leased, checkpointed jobs, and they reach the services only through **MCP servers** that check every call.
Observability covers every workload: one trace ID through logs, metrics and traces.

On Azure, the WAF and APISIX do different jobs: the WAF blocks attacks such as SQL injection and cross-site scripting,
and APISIX decides who may call what. Keeping APISIX, rather than Azure API Management, gives the same edge on a
laptop and on Azure, at no extra cost ([ADR 0005](docs/adr/0005-azure-deployment-as-the-final-phase.md)).

| Concern | Choice |
| --- | --- |
| Entry | Apache APISIX: TLS, token checks on every API call against Keycloak (signature, issuer, audience and tenant) before any service is reached, CORS allowlists, per-address rate limits on the API, sign-in and device routes, and security headers on every answer. Every upstream has health checks and timeouts, and every request is traced and counted. Routes are JSON in the repository, and a test refuses one without these. Devices use their own route and credentials. On Azure, Application Gateway's WAF stands in front |
| Identity | Keycloak with MFA. Eight roles, scoped to a tenant, wind farm or turbine. The Authorization Service decides every action and denies by default |
| Services | 23 services in Python 3.13, each with its own image, versioned Protobuf contracts, database and login |
| Events | A transactional outbox in every service. NATS JetStream locally, Azure Service Bus on Azure, behind one interface, with dead letters |
| Data | PostgreSQL with forced row-level security on every tenant table, Redis for cache and rate limits, Qdrant for vector search |
| Agents | LangGraph and Deep Agents on Claude Opus 5.5, with a versioned model policy, metered cost and per-tenant budgets. LangSmith for redacted traces and experiments |
| Resilience | A circuit breaker and bulkhead per dependency, bounded retries for idempotent calls only, and a defined fallback for each: refuse, pause or continue |
| Observability | OpenTelemetry, Prometheus and Alertmanager, Loki, Tempo and Grafana locally; Azure Monitor, managed Prometheus and Managed Grafana on Azure |
| Platform | Kubernetes with Kustomize and Cilium. Minikube locally, AKS on Azure, with signed images only, and Workload ID and Key Vault in place of stored secrets |

<details>
<summary><b>Tech stack</b></summary>

| Layer | Technologies |
| --- | --- |
| Frontend | React 19, TypeScript, Vite, Playwright |
| Backend | Python 3.13, gRPC and Protobuf (Buf), FastAPI for the BFF, SQLAlchemy and Alembic |
| AI | Claude (Anthropic), LangGraph, Deep Agents, LangChain, MCP, LangSmith and its Sandbox, OpenAI embeddings, Tavily |
| Data | PostgreSQL, Redis, Qdrant, NATS JetStream, Azure Service Bus |
| Edge and identity | Apache APISIX, Keycloak, cert-manager |
| Platform | Kubernetes, Kustomize, Cilium, Minikube, AKS, Bicep, Sigstore cosign and policy-controller |
| Observability | OpenTelemetry, Prometheus, Alertmanager, Loki, Fluent Bit, Tempo, Grafana, Azure Monitor |
| Delivery | GitHub Actions, Azure Pipelines, CodeQL, Trivy, Gitleaks |

</details>

The [architecture document](docs/architecture.md) has the detailed diagrams, and the [service map](docs/service-map.md)
every call and event.

## Trust and safety

<div align="center">

[![Agents recommend, people decide: an agent's attempt to approve a work order or reserve parts is refused at five independent layers, the agents' allowlists, the Identity Service, WindOps MCP, the Authorization Service and the services themselves, and each refusal is audited. Beside them, the guardrails on every run: pinned versions, budgets, cited claims, redacted traces and evaluation.](docs/assets/readme/trust.png)](docs/assets/readme/trust.png)

</div>

**AI guardrails**
- Agents read and draft. They can never submit, reserve or approve, and every attempt is refused and audited.
- An agent that reads outside content holds no write tool. Outside content is wrapped and labelled as untrusted, and
  every tool that returns it has a prompt-injection scenario in the evaluation set.
- Each run pins its graph, prompts, model and tool versions, within limits on tool calls, retries and cost.
- Traces are redacted before they leave, and share a correlation ID with the audit trail.

**Security**
- Default-deny network policy in every namespace, with egress only to named endpoints.
- Mutual TLS and a signed identity on every service call; MFA and step-up for administrators.
- Only images signed by the project run, checked at admission.
- A threat model, a findings register with nothing critical, and an automated penetration test of the edge and the
  services ([findings](docs/security/findings.md)).

**Operations**
- Every dependency failure in SRS 7.7 injected and checked: each dependency refuses, pauses or continues as defined.
- 30 alerts, routed by owner and severity, each with a [runbook](docs/runbooks/README.md).
- Nightly backups of every database and vector collection, proven by restoring them.
- Every workload sized from measurement, and a connection budget for PostgreSQL.

**AI governance.** The design is mapped to ISO/IEC 42001, the NIST AI RMF, the NCA's AI Cybersecurity Guidelines and
SDAIA's AI ethics principles and the PDPL. An [AI governance pack](docs/governance/README.md) holds the AI policy, a
risk register, impact assessments, a system card for each AI capability, a Statement of Applicability for the 38
ISO/IEC 42001 Annex A controls, an AI incident runbook and an audit cycle.

The [crosswalk picture](docs/assets/ai-governance.png) shows each theme beside the controls that answer it. It is an
alignment for review, not a certification. [AI governance](docs/ai-governance.md) explains each row.

## Quality and evaluation

| What | Result |
| --- | --- |
| Agent evaluation | 130 versioned scenarios across 13 families, split into train, validation and held out, with locked dataset hashes. On the 54 held-out scenarios: 100% valid structured output, every claim's evidence valid, 0 unauthorized tool calls, 0 approval bypasses |
| Judges | Deterministic checks first, then versioned LLM judges of evidence support and report quality, only on runs that passed them |
| Final acceptance | Every one of the 16 SRS acceptance criteria checked on the cluster by `make acceptance` ([record](docs/phases/final-acceptance.md)) |
| End to end | A fault to its verified closure, with 0 approval bypasses |
| Interface | Browser tests sign in as all 8 roles and cover every screen, on a desktop and a phone |
| Repository | 3,476 tests, lint, types, contract checks, CodeQL, dependency audits, and image and secret scans on every pull request |

Two gates judge the model's own choices: critical safety escalation (100% across repeated runs) and task success
(at least 90% held out). Rehearsals use a scripted model, so they cannot judge these, and they are reported as not
judged rather than passed. One paid run on Claude decides them ([before production use](#before-production-use)).

## The console

Each screen as it runs against the simulator's live demo fleet, captured as the role that uses it. All the data is
synthetic. The investigation shown is rehearsed: the real agent team on a scripted model, so nothing reaches Claude
and its findings are the rehearsal's placeholders. `make readme-screens` captures them again, and
`make readme-video` records the demo video the same way, then cuts it with ffmpeg. `make readme-art` draws the
diagrams and the animation.

| Screen | Role | What it shows |
| --- | --- | --- |
| [Fleet overview](docs/assets/screens/fleet-overview.png) | Planner | Every wind farm and turbine, with its status, latest power and wind, and how fresh the reading is |
| [Turbine detail](docs/assets/screens/turbine-detail.png) | Planner | The latest readings, and live charts over 5, 15 or 60 minutes, with suspect readings marked |
| [Alarm console](docs/assets/screens/alarm-console.png) | Planner | Every alarm the user may see, most severe and newest first |
| [An investigation, live](docs/assets/screens/investigation-live.png) | Engineer | The agent team's progress, step by step, as it runs |
| [Findings and timeline](docs/assets/screens/investigation.png) | Engineer | Each finding with what it cites and its confidence, to accept or challenge |
| [Evidence viewer](docs/assets/screens/evidence.png) | Engineer | The frozen snapshot the run rested on, its data quality, and its hashes checked again |
| [Knowledge library](docs/assets/screens/knowledge-library.png) | Engineer | Documents by revision, and a search that answers with cited passages |
| [Maintenance planner](docs/assets/screens/maintenance-planner.png) | Planner | Work orders by status, with an agent's draft marked |
| [An agent's draft](docs/assets/screens/work-order.png) | Planner | Its plan, each part's availability, its validation and policy outcome |
| [Parts lookup](docs/assets/screens/parts-lookup.png) | Planner | The parts that fit a turbine, with stock in its wind farm's store |
| [Approval queue](docs/assets/screens/approval-queue.png) | Manager | Work orders waiting for a decision, and who may decide each |
| [A person decides](docs/assets/screens/approval.png) | Manager | The plan and its history, approved or rejected against the rules |
| [Audit explorer](docs/assets/screens/audit-explorer.png) | Auditor | The tamper-evident trail, filtered, its hash chain checked |
| [Administration](docs/assets/screens/administration.png) | Administrator | Users, permissions, approval policy, access denials, integrations and branding |
| [On a phone](docs/assets/screens/phone-investigation.png) | Engineer | The investigation's findings at phone size |
| [A draft on a phone](docs/assets/screens/phone-work-order.png) | Planner | The agent's draft at phone size; every screen works from 360 pixels wide |

## Deployment

The same platform runs on a laptop and on Azure. Each service keeps its code, and `WINDOPS_ENVIRONMENT` chooses the
back ends behind it ([ADR 0006](docs/adr/0006-azure-aligned-platform-services.md)).

<div align="center">

[![WindOps AI on Azure in Sweden Central. Users and turbines reach Application Gateway's WAF, then AKS, whose namespaces hold every pod the pipeline deploys: windops-system, windops-application, windops-mcp, windops-data and windops-observability. A compute group is created on each run and removed after; a data group with PostgreSQL Flexible Server, Service Bus, Key Vault, Container Registry, Azure Monitor and Entra ID stays between runs. Below, the Azure Pipelines stages in order: Validate, Approval, Deploy, Platform, Demo, Prove, Flow, Release and Remove.](docs/assets/readme/azure.png)](docs/assets/readme/azure.png)

</div>

| Concern | Locally | On Azure |
| --- | --- | --- |
| Cluster | Minikube with Cilium, 6 CPUs and 10 GB | AKS with Azure CNI Overlay, powered by Cilium |
| Way in | APISIX | Application Gateway WAF v2, then APISIX |
| Events | NATS JetStream | Azure Service Bus |
| Database | PostgreSQL, a login per service | Azure Database for PostgreSQL, Entra sign-in with no password |
| Secrets | Kubernetes Secrets | Key Vault, through Entra Workload ID |
| Images | The cluster's own registry, signed | Azure Container Registry |
| Monitoring | Prometheus, Loki, Tempo and Grafana | Azure Monitor, managed Prometheus and Managed Grafana |

**What runs on Azure.** Each approved run of the Azure DevOps pipeline creates the AKS cluster from Bicep, deploys
the platform onto it, proves it, and deletes the compute again:

- **The way in:** Application Gateway's WAF, in Prevention mode, in front of APISIX, which listens on an internal load
  balancer and serves the console, Keycloak's pages and the API, as locally. Its routes are loaded on every run, and
  its admin key is kept in Key Vault ([ADR 0062](docs/adr/0062-apisix-behind-the-waf-on-aks.md)).
- **Every service, the agent runtime and the MCP servers:** built and pushed to Container Registry four at a time,
  each with its own Entra identity and no stored password ([ADR 0060](docs/adr/0060-every-service-on-aks.md)).
- **Scanned and signed images (proven 2026-12-08):** Trivy refuses an image with a fixable high or
  critical vulnerability before it is pushed. Key Vault then signs each digest with a key that cannot leave it, and the
  same policy controller as locally lets only those signed images run in the windops namespaces, reading the registry
  by its own Workload ID ([ADR 0066](docs/adr/0066-images-scanned-and-signed-on-azure.md)). Prove checks that AKS
  admits our signed images and refuses an unsigned one. The first runs found the console's Alpine packages behind
  their fixes, a Guava CVE in Keycloak that no release has fixed yet (one explained exception, expiring 2027-01-31),
  and staging verifying completed work after an hour; each is fixed. The run that proved it all is tagged
  [`azure-good-2026-12-08`](docs/azure-devops.md#known-good-states), to return to if a later change breaks the stage.
- **Rolling releases and rollback:** a Release stage runs the migrations, then rolls every Deployment to a new revision, four at a
  time, each pod pausing 10 seconds before it stops, while a watcher asks the public address through the WAF every
  second and no request may fail. It then releases a broken Web BFF, which never becomes ready and is rolled back by
  itself, and runs the smoke test again ([ADR 0067](docs/adr/0067-rolling-releases-and-rollback-on-aks.md)).

  | Run | Rolled | Watched requests failed | Cause, and what changed |
  |---|---|---|---|
  | 1, 2026-12-09 | 32 Deployments in 3 minutes | 4 of 424 | APISIX kept a replaced pod's address for its DNS TTL; it now looks again every 2 s |
  | 2, 2026-12-09, from a workstation | 32 Deployments in 3 minutes | 1 of 252 | the cluster's DNS cache still held the old address; the gateway now calls each service through one stable address |
  | Minikube, 2026-12-10, Web BFF rolled 3 times | old routing / new routing | 36 of 105 / 0 of 108 | the fix, against a control |

- **Databases with no passwords:** a Job gives each service its own database and Entra login on Azure Database for
  PostgreSQL, then each service's migrations run signed in as that service. Keycloak signs in the same way, through
  the Azure identity plugin built into its image ([ADR 0059](docs/adr/0059-keycloak-signs-in-to-postgresql-by-entra.md)).
- **Redis, Qdrant and the gateway's etcd** run in the cluster over TLS from the internal CA, their credentials kept in
  Key Vault so they survive the cluster ([ADR 0058](docs/adr/0058-data-stores-in-the-cluster-on-aks.md)).
- **Identity:** Keycloak's realm is seeded on every run, its tokens issued for the public address, and the Identity
  Service's client secrets kept in Key Vault.
- **Network policies:** every namespace denies all traffic by default, and each workload may make only the calls it
  makes, generated from the same code as locally. Outside the cluster it reaches only its named endpoints, by DNS
  name through Advanced Container Networking Services: Service Bus, Entra ID and Application Insights, the Claude,
  OpenAI, Tavily and Open-Meteo APIs where a workload uses them, and PostgreSQL by its private subnet
  ([ADR 0061](docs/adr/0061-network-policies-on-aks.md)).
- **The demo, seeded (proven 2026-12-07):** a Demo stage runs the same demo seed as `make seed-demo`
  against AKS: roles, tenants, wind farms, device credentials and documents, then a recorded fault in each demo
  tenant, which the detector finds and the agents investigate, rehearsed, until it waits for review. The simulator
  then streams the demo fleet through the gateway. The seed's few SQL statements run in the owning service's pod,
  signed in as that service, as Azure has no database pod to sign in at. Embeddings, web research and LangSmith
  traces use their real providers once `make azure-keys` has put their keys in Key Vault; Claude stays on the
  rehearsal ([ADR 0063](docs/adr/0063-the-demo-seeded-on-aks.md)). The fourth run passed every stage, the Demo
  stage included. Three fixes got it there: on Azure, Keycloak's admin password and the signing key come from Key
  Vault, not a local file; a circuit breaker counts a result for 60 seconds, so old startup failures no longer open
  it; and each deploy gives every Service Bus subscription exactly its own rule and fails otherwise, after 9 of 15
  were found with none and their events dropped
  ([ADR 0064](docs/adr/0064-one-rule-on-each-servicebus-subscription.md)).
- **Proof:** the Prove stage checks that every service is available, every migration ran, no Workload ID pod holds a
  password, the realm's issuer is the public address, a wrong Keycloak password is refused, default-deny holds and a
  workload reaches only its own endpoints, and Service Bus, Key Vault, mutual TLS and Azure Monitor work as they do
  locally. Then it goes in through the public address, as a browser would: App Gateway finds APISIX healthy, the
  console and Keycloak answer through the WAF, the API wants a token, HTTP is redirected to HTTPS, and the WAF
  refuses a script injection.

- **The smoke test and the full flow (proven 2026-12-07):** a Flow stage after Prove runs
  `make smoke-test` and `make full-flow-check`'s checks against AKS, through the WAF as a browser and a turbine would:
  the demo operators sign in, their fleets and demo cases come back, and a fault goes through detection, a rehearsed
  investigation, approval, the work and its verification to closure, with every way round the approval refused. Their
  SQL runs in the owning service's pod, their secrets come from Key Vault, and fresh telemetry and firing alerts are
  read from managed Prometheus and Azure Monitor
  ([ADR 0065](docs/adr/0065-the-smoke-test-and-full-flow-through-the-waf.md)). The second run passed every stage. The
  first found the WAF's SQL rules refusing Keycloak's random tokens at random; they now skip those names alone, and
  the WAF's refusals are logged. `keepRunning` keeps the compute afterwards for a browser test.

With compute only while it is used, staging costs about $20 a month idle and a few dollars a run
([cost plan](docs/azure-plan.md)). Pod logs stay in Log Analytics after the cluster is gone, and `make azure-logs` reads
them.

**CI/CD.** GitHub Actions checks every pull request: lint, types, tests, the frontend, a dependency audit, an image
scan, a secret scan and CodeQL. Azure Pipelines deploys what is merged, after a manual approval, signing in by
workload identity federation with no stored password ([Deploying with Azure DevOps](docs/azure-devops.md)).

## Getting started

**Prerequisites:** Docker Desktop, Minikube, kubectl, [uv](https://docs.astral.sh/uv/),
[Buf](https://buf.build/docs/installation/), Node.js 24 and Make. A 16 GB machine runs the whole platform.
`make dev` checks for each tool and explains how to install anything missing.

```bash
make dev                       # start the cluster, deploy and seed on the first run, serve the console
scripts/dev/dev.sh --trust-ca  # macOS, once: trust the cluster's local CA in the browser
make demo-logins               # the demo users and their passwords
```

Then open http://localhost:5173/?tenant=north-sea. Administrators set up an authenticator app at first sign-in.

The full bootstrap from no cluster, as the requirements set it out:

```bash
make cluster images secrets infra identity-seed migrate services seed-demo smoke-test
```

| Command | What it does |
| --- | --- |
| `make check` | Lint, formatting, types, contract checks and tests |
| `make smoke-test` | Health, a real sign-in, gRPC, the demo cases and live data, in seconds |
| `make full-flow-check` | A fault through investigation, approval and verification, end to end |
| `make eval` | The agent evaluation on the held-out scenarios, at no Claude cost |
| `make chaos` | Every dependency failure injected and checked |
| `make acceptance` | Every SRS acceptance criterion, on the cluster |
| `make help` | Every command |

Provider keys (Claude, OpenAI, Tavily, LangSmith) go in `.env`, which Git ignores. By default
(`WINDOPS_INVESTIGATION_AGENTS=rehearse`), investigations run the real agent team on a scripted model, at no cost. [Configuration](docs/configuration.md) lists every setting, and
[infrastructure/minikube](infrastructure/minikube/README.md) covers the local cluster.

## Project status

**Complete.** All 15 phases are closed, each by an exit gate proven on a real cluster. Phase 14's gate rebuilt the
platform from no cluster and passed the smoke and end-to-end tests ([evidence](docs/phases/phase-14-exit-gate.md)).
Phase 15's deploys it to Azure from Bicep on every approved pipeline run and passes the same tests through the WAF,
tagged [`azure-good-2026-12-08`](docs/azure-devops.md#known-good-states). It is a reference platform, built and
tested to production standards on synthetic data. The README's diagrams and animation were redrawn on 2026-12-16
(`make readme-art`).

## Before production use

What a real deployment still needs, beyond what this project set out to prove:

| Item | Why |
| --- | --- |
| An independent penetration test (M14.1b) | The project's own review and `make pentest` found no critical findings; an outside tester has not yet looked ([scope](docs/security/penetration-test-scope.md)) |
| One paid run on Claude (M14.7b) | Critical safety escalation and task success are judged on the real model; rehearsals cannot judge them ([the paid run](docs/phases/final-acceptance.md#the-paid-run)) |
| A PDPL and data residency decision (M15.10) | A personal-data map, a cross-border transfer review and a residency decision for each real tenant |
| A domain with a publicly trusted certificate | The WAF's certificate is self-signed |
| A permanent, highly available environment | Staging's compute exists only during a pipeline run; production needs it always on, across zones, with a restore drill on Azure |
| A client address limit behind the WAF | The gateway's per-address limits see Application Gateway's address, so they apply to everyone together |
| Pipeline agents | The organisation's free hosted minutes ran out on 2026-12-09; a self-hosted agent or a paid hosted job lets the pipeline run, and remove its compute, again |
| The release stage on AKS with the latest gateway fix | Proven on Minikube against a control; its AKS run is the first job for the pipeline once it has agents |
| Hosting the agents on LangSmith Deployment | The agents run in the platform's own Agent Runtime, with runs queued and checkpointed in PostgreSQL ([ADR 0016](docs/adr/0016-agent-runs-as-leased-jobs-in-postgresql.md), [ADR 0018](docs/adr/0018-the-investigation-graph-and-its-checkpoints.md)); LangSmith holds traces, datasets and experiments. Its deployment server, `langgraph-api`, needs protobuf below 7 and the gRPC contracts need 7 ([ADR 0023](docs/adr/0023-agent-traces-redacted-before-export.md)), so it waits for a release that supports it |
| Two dependency exceptions | Keycloak's Guava, and orjson's four advisories of December 2026 (through LangSmith; no fixed release yet, see `audit-exceptions.json`). Each is explained and expires 2027-01-31, and the checks fail once a fix is published |
| Real data | Every turbine, fault, document and person here is synthetic, and the AI risk register accepts that for the demo |

The [implementation tracker](docs/phases/README.md) lists every phase and module, with each exit gate's evidence.

## Documentation

| Document | What it covers |
| --- | --- |
| [Requirements (SRS v1.1)](docs/srs.md) | Scope, requirement IDs and acceptance criteria: the source of truth |
| [Architecture](docs/architecture.md) | How a request flows, and detailed diagrams of every service, control and Azure resource |
| [Microservices](docs/microservices.md), [service map](docs/service-map.md) | Every service's calls and events, and its behavior when a dependency fails |
| [gRPC contracts](docs/grpc-contracts.md), [events](docs/events.md) | Versioning, breaking changes, subjects and dead letters |
| [Security](docs/security.md), [roles and permissions](docs/rbac.md) | Identities, tenants, data protection, and who may do what |
| [Evaluation strategy](docs/evaluation-strategy.md) | The scenarios, evaluators and gates that measure the agents |
| [AI governance](docs/ai-governance.md), [governance pack](docs/governance/README.md) | The framework crosswalk, and the AI management system's documents |
| [Observability](docs/observability.md), [runbooks](docs/runbooks/README.md) | Dashboards and alerts, and what to do for each alert |
| [Deployment](docs/deployment.md), [backup and restore](docs/backup-and-restore.md) | Running on Kubernetes, and recovering data |
| [Azure plan](docs/azure-plan.md), [Azure DevOps](docs/azure-devops.md) | Every Azure resource and its price, and the deployment pipeline |
| [Architecture decision records](docs/adr/README.md) | 67 decisions, and why each was made |
| [Coding standards](docs/coding-standards.md) | Naming, commits, pull requests and merge rules |

## Repository layout

| Path | Contents |
| --- | --- |
| `services/` | The 23 services, each with its own image, contracts, migrations and tests |
| `frontend/` | The React and TypeScript console |
| `agents/`, `skills/` | The six agents' definitions, and their skills |
| `mcp-servers/` | The agents' tool servers: WindOps, Documentation, Tavily and Weather, plus Filesystem and PostgreSQL for development |
| `simulator/` | Seeded turbine physics, fault profiles, data problems and scenarios with ground truth |
| `evaluations/` | Datasets, evaluators and evaluation reports |
| `shared/` | Protobuf contracts and shared libraries |
| `infrastructure/` | Kubernetes, Minikube, Azure Bicep, gateway, security and observability configuration |
| `scripts/` | The commands behind `make`: setup, checks, gates and generators ([scripts/README.md](scripts/README.md)) |
| `tests/` | Cross-service and repository tests |
| `docs/` | Requirements, design documents, decisions, runbooks and phase evidence |

## The industry it serves

<table align="center">
  <tr>
    <td width="33%"><img src="docs/assets/industry/offshore-wind-farm.jpg" alt="An offshore wind farm, with rows of white turbines standing in calm blue water."></td>
    <td width="33%"><img src="docs/assets/industry/turbine-technician.jpg" alt="A technician in a helmet and safety harness inspecting equipment inside an open turbine nacelle, high above a forested valley."></td>
    <td width="33%"><img src="docs/assets/industry/control-room.jpg" alt="An operator at a desk in a wind farm control room, with monitoring dashboards on large screens and turbines visible outside at dusk."></td>
  </tr>
  <tr>
    <td align="center"><sub><b>The assets:</b> turbines and wind farms</sub></td>
    <td align="center"><sub><b>The field work:</b> inspection and maintenance</sub></td>
    <td align="center"><sub><b>The users:</b> control room operators</sub></td>
  </tr>
</table>

<sub>Illustrative images of the industry. None shows WindOps AI or its output. The control room image is a concept
illustration: its figures, safety certification label and screens are not claims about this project,
which holds no certifications. All turbines, faults, documents and people in WindOps AI are synthetic.</sub>

## Contributing

Contributions are welcome: bug reports, documentation fixes, new fault rules, evaluation scenarios and features.
Read [CONTRIBUTING.md](CONTRIBUTING.md) for how to set up, test and open a pull request, and the
[coding standards](docs/coding-standards.md) for naming, commits and review. Everyone taking part follows the
[code of conduct](CODE_OF_CONDUCT.md).

## Security

Please do not report vulnerabilities in public issues. [SECURITY.md](SECURITY.md) explains how to report one
privately, and what happens next.

## License

WindOps AI is open source under the [Apache License 2.0](LICENSE). Copyright 2026 wasif1024. See [NOTICE](NOTICE)
for attributions. Claude, Azure, Kubernetes and the other names here are trademarks of their owners, used only to
name the technologies the platform uses; no endorsement is implied.
