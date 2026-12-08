# Deploying with Azure DevOps

Azure Pipelines deploys WindOps AI to Azure. GitHub Actions still checks every pull request, and the pipeline deploys
what is merged to `main`. It deploys one environment, **staging**: the test stage the plan prices
([docs/azure-plan.md](azure-plan.md)), and the one shown in demos. A `live` production environment would use the same
pipeline with its own environment and variable group.

`test` is not used as an Azure environment's name: `WINDOPS_ENVIRONMENT=test` belongs to the unit tests, and is the
only value that allows plaintext gRPC.

## What a run does

[infrastructure/azure/pipelines/azure-pipelines.yml](../infrastructure/azure/pipelines/azure-pipelines.yml):

| Stage | What it does | Cost |
| --- | --- | --- |
| Validate | The Azure tests, and a `what-if` of every change. Creates nothing | $0 |
| Deploy | `make azure-up`, after someone approves the `windops-staging` environment | $1.25 an hour from here |
| Platform | `make azure-platform`: builds the services' images and pushes them to the registry, writes their settings to Key Vault, installs cert-manager with the internal CA, deploys the Collector, gives each service its database and Entra login, runs the migrations, then deploys the gateway, console and services, and loads the gateway's routes | |
| Demo | `make azure-demo`: the demo seed against AKS, as `make seed-demo` runs locally: roles, tenants, assets, devices, documents and a rehearsed case in each demo tenant, then the simulator ([ADR 0063](adr/0063-the-demo-seeded-on-aks.md)) | |
| Prove | The AKS nodes are Ready, events pass their five-scenario contract on Service Bus, and the services prove Workload ID, Key Vault, mutual TLS and Application Insights (below) | |
| Flow | `make azure-smoke`, then `make azure-flow`: the smoke test and the full flow, from a fault to its closure, through the WAF ([ADR 0065](adr/0065-the-smoke-test-and-full-flow-through-the-waf.md)) | |
| Release | `make azure-migrate`, then `make azure-release`: every Deployment rolled to a new revision while a watcher asks the public address every second and no request may fail, then a broken Web BFF release that never becomes ready and is rolled back, then the smoke test again ([ADR 0067](adr/0067-rolling-releases-and-rollback-on-aks.md)) | |
| Remove compute | `make azure-down`, when Prove or Deploy failed and when the run was cancelled, so no vCPU is left running | back to about $20 a month |

Cancelling a run stops only the agent: Azure Resource Manager keeps creating resources. So Remove compute still runs
after a cancel, cancels any deployment still running in Azure, and then deletes the compute. When a run is rejected
or cancelled before anything was deployed, it finds no resource group and creates nothing.

A run takes about two hours, so it costs about $2.50. To keep the compute for a live demo, tick **Keep the compute running**
when starting the run, and run `make azure-down` afterwards. The **Delete everything** option runs `make
azure-destroy` instead, after the same approval.

Azure DevOps itself is free here. Its free tier gives one Microsoft-hosted job at a time, up to 60 minutes each, and
1,800 minutes a month. Enabling it needs the organization linked to the Azure subscription for billing, which costs
nothing on the free tier.

## What Prove checks

Every service runs, with the agents and their MCP servers: all of the azure overlay but the gateway, the console and
the simulator, which come with the public address. Redis, Qdrant and the gateway's etcd run in the cluster too, from the local manifests, with
their credentials kept in Key Vault ([ADR 0058](adr/0058-data-stores-in-the-cluster-on-aks.md)). Keycloak runs
there too, signed in to PostgreSQL by its own Entra identity with no password
([ADR 0059](adr/0059-keycloak-signs-in-to-postgresql-by-entra.md)). Its realm is seeded on every run, with the demo
logins and the Identity Service's client kept in Key Vault ([ADR 0060](adr/0060-every-service-on-aks.md)).

| Check | What it proves |
| --- | --- |
| Two nodes are Ready | AKS is up |
| Events pass their contract on the deployed Service Bus | The same five scenarios NATS passes (M4A.3) |
| Every service is Available | All of them, the agents and MCP servers among them: each read its Secrets from Key Vault through the CSI driver, and its certificate from cert-manager |
| Each service's migrations completed | It signed in to PostgreSQL as its own Entra identity, with no password |
| No Workload ID pod is given a password | Nothing stored replaces Workload ID |
| The sample caller answers through a port-forward | The caller called the responder over gRPC with mutual TLS and a signed identity, which the responder requires |
| Application Insights has the echo's request | Traces reach Azure Monitor through the Collector |
| Redis, Qdrant and etcd are ready | Each runs with its certificate from the internal CA, and its disk where it keeps data |
| Redis answers PING over TLS, and refuses a wrong password | Its access list, made from Key Vault, is the one it enforces |
| Qdrant answers over TLS with its API key, and refuses a caller without it | Through a port-forward, verified against the internal CA |
| etcd is healthy | The gateway's configuration store is ready for APISIX |
| Keycloak is given no database password, and is ready | Its JDBC plugin signed in to PostgreSQL as `id-windops-keycloak` by Workload ID, and made its tables |
| Keycloak's administrator signs in, and a wrong password is refused | Through a port-forward, over TLS from the internal CA |
| The windops realm is seeded, its issuer the public address | Tokens will name `https://<gateway address>/auth/realms/windops`, as browsers will reach it |

Application Gateway is created, but its backend shows as unhealthy and its public address returns an error. APISIX, and
the internal load balancer at `10.40.7.250` that App Gateway sends traffic to, come in M15.7, so the public address
is not part of the proof yet.

## When a run fails

Remove compute deletes the cluster, but its logs stay. Container insights sends every pod's output to Log Analytics,
in the data group, about 5 minutes after it is written, and keeps it for 30 days:

```bash
make azure-logs                                   # the last 2 hours, every WinDops pod
make azure-logs SINCE=6h POD=windops-postgres-provision
```

A failed migration or setup Job also prints its last 20 log lines in the Platform step's own log.

## Known-good states

Each tag marks a commit whose whole pipeline run passed, from Deploy to Flow. If a later change breaks a stage, compare
with the tag (`git diff <tag> main`), or run the pipeline on it: **Run pipeline**, then choose the tag under
*Branch/tag*.

| Tag | Commit | Proven |
|---|---|---|
| `azure-good-2026-12-08` | `9a6b257` | Every image scanned and signed in Key Vault, only signed images admitted on AKS, the demo seeded, and the smoke test and full flow through the WAF (Phase 15 steps 1 to 6a) |

## Stopping PostgreSQL every night

Azure starts a stopped PostgreSQL server again after 7 days. A second pipeline,
[azure-postgres-stop.yml](../infrastructure/azure/pipelines/azure-postgres-stop.yml), runs every night at 02:00 UTC
and stops it again, unless the compute group exists because a demo is using it. It needs no approval, as it only
ever stops things, and takes about 3 minutes.

## Signing in with no secret

The pipeline signs in to Azure as its own managed identity, `id-windops-pipeline`, through **workload identity
federation**. Azure trusts tokens from only this project's `windops-staging` service connection, so no password,
key or certificate exists to leak or expire.

| The identity has | So it can | It cannot |
| --- | --- | --- |
| Contributor on the subscription | Create the resources in the Bicep | Grant access to anyone |
| Role Based Access Control Administrator, with a condition | Grant and remove only the built-in roles the Bicep uses | Make anyone an Owner, or grant any other role |

The deploy gives it the same Key Vault, Service Bus and cluster roles as the operator, through the Bicep's `admins`.
When the Bicep grants a role it did not before, run `make azure-pipeline-roles` once, before approving the run: it
shows the roles it would add or remove from the condition, and changes it only when you agree.
Each run allows the agent's IP address through the firewalls while it deploys, and `make azure-down` removes it
again, keeping only `AZURE_OPERATOR_IP_RANGES`.

## Set it up once

1. **Create the organization and project.** At [dev.azure.com](https://dev.azure.com), create an organization and a
   private project named `windops-ai`. Under **Organization settings, Billing**, link the Azure subscription, which
   turns on the free tier of parallel jobs.
2. **Create the service connection.** In **Project settings, Service connections**, create a new **Azure Resource
   Manager** connection. Choose **App registration or managed identity (manual)** with **Workload identity
   federation**, and name it `windops-staging`. Use the **Azure Cloud** environment and the **Subscription** scope
   level, with your subscription's ID and name. Azure DevOps then shows an **Issuer** and a **Subject identifier**:
   leave the page open. New connections show Entra's issuer, `https://login.microsoftonline.com/<tenant>/v2.0`,
   with a `/eid1/...` subject; older ones showed `https://vstoken.dev.azure.com/...` with `sc://...`. Both work.
3. **Create the pipeline's identity in Azure.** Put the two values in `.env` as `AZURE_PIPELINE_ISSUER` and
   `AZURE_PIPELINE_SUBJECT`, then, signed in with `az login`, run:

   ```bash
   make azure-pipeline-identity
   ```

   It checks the issuer is your subscription's tenant, asks first, creates the free identity and its two roles, and
   prints the subscription, client and tenant IDs. Enter them in the service connection, then select **Verify and
   save**.
4. **Create the variable group.** In **Pipelines, Library**, add a variable group named `windops-staging` with the
   values the command printed, plus:

   | Variable | Value |
   | --- | --- |
   | `AZURE_SUBSCRIPTION_ID` | Printed by step 3 |
   | `AZURE_OPERATOR_OBJECT_ID` | Printed by step 3: your own Entra object ID |
   | `AZURE_PIPELINE_PRINCIPAL_ID` | Printed by step 3 |
   | `AZURE_ALERT_EMAIL` | Where budget and alert emails go |
   | `AZURE_OPERATOR_IP_RANGES` | Your public IPv4 address, so you can reach the cluster too |

   None of them is a secret, so none needs to be marked secret.
5. **Create the environment and its approval.** In **Pipelines, Environments**, create `windops-staging`. Under
   **Approvals and checks**, add an **Approvals** check with yourself as the approver. Every deploy and destroy then
   waits for you.
6. **Create the pipeline.** In **Pipelines**, choose **New pipeline**, then **GitHub**, and select
   `wasif1024/windops-ai`. This installs the Azure Pipelines app on the repository. Then choose **Existing Azure
   Pipelines YAML file** and `infrastructure/azure/pipelines/azure-pipelines.yml`. Grant it the service connection and
   variable group when the first run asks.

7. **Create the nightly pipeline.** The same way, choose
   `infrastructure/azure/pipelines/azure-postgres-stop.yml`, then **Save**. Its schedule starts it each night.

After that, a merge that changes the Azure files starts a run, and **Run pipeline** starts one by hand.
