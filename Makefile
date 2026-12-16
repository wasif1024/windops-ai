# Developer commands. SRS section 11.4 defines the deployment targets.

.DEFAULT_GOAL := help

PROTO_DIR := shared/protobuf
CONTRACTS_BASELINE ?= origin/main
# Commands name this profile and context directly, so they cannot reach another cluster. It is
# WINDOPS_KUBE_CONTEXT in .env, and windops when that is unset.
CLUSTER := $(or $(shell python3 scripts/lib/settings.py WINDOPS_KUBE_CONTEXT 2>/dev/null),windops)
OVERLAY ?= local
KUBERNETES_DIR := infrastructure/kubernetes
# The cluster's own registry, on the node (ADR 0054). Images are pushed and signed there.
REGISTRY := localhost:5000

# Targets a later module delivers, as <target>:<module>. They fail until then, so a
# command that does nothing yet can never look like it passed.
PLANNED_TARGETS :=

.PHONY: help dev seed-demo smoke-test acceptance chaos demo-logins config install lint format typecheck test audit contracts contracts-gen check logs services sample-check autoscaling-check load-test capacity alerts-check phase-1-gate service images scaffold-check cluster cluster-stop cluster-delete pause-workloads resume-workloads cluster-check infra secrets clean gateway gateway-routes gateway-forward gateway-check observability-forward observability-check postgres-provision connection-budget connections-check postgres-check redis-check qdrant-check nats-check migrate migration migrate-check outbox-check audit-check events-check dead-letters firing metric runbooks-check phase-2-gate phase-3-gate phase-4-gate route-sweep identity-seed identity-check mfa-check mtls-check data-tls-check authorization-seed authorization-check policy-change-check identity-service-check tenant-seed tenant-check egress-check cross-tenant-check edge-check openapi readme-screens readme-video readme-art readme-demo bff-check pentest signing-check backup backups restore backup-check gateway-policy-check token-exchange-check agent-identity-check mcp-check mcp-servers-check frontend-test frontend-check admin-api-check platform-api-check security-check asset-seed asset-check telemetry-devices telemetry-check simulator-check telemetry-storage-check cms-check data-quality-check snapshot-check freshness-check fault-stream-check alarm-check fault-rules-check detection-check case-check fault-case-check maintenance-check inventory-check approval-check stale-check resume-check notification-check verification-check stale-watch-check full-flow-check phase-5-gate policy-check impact-check weather-check boundary-check weather-outage-check phase-6-gate citation-check phase-7-gate vendor-check runtime-check workflow-check agent-tools-check team-check planner-check agent-denial-check trace-check sandbox-check progress-check regression eval eval-report live-suite evaluation-check scenarios scenarios-lock phase-8-gate phase-9-gate phase-10-gate phase-11-gate phase-12-gate phase-13-gate phase-14-gate browser-coverage-check claude-check claude-policy-lock knowledge-seed knowledge-check retrieval-check research-check servicebus-provision servicebus-check autoscaling azure-overlay azure-monitoring azure-foundation azure-plan azure-up azure-down azure-destroy azure-platform azure-demo azure-keys azure-prove azure-smoke azure-flow azure-migrate azure-release azure-stop-postgres azure-logs azure-pipeline-identity azure-pipeline-roles $(foreach item,$(PLANNED_TARGETS),$(firstword $(subst :, ,$(item))))

help: ## Show the available commands
	@grep -E '^[a-z-]+:.*## ' $(firstword $(MAKEFILE_LIST)) | sed -E 's/:.*## /|/' | awk -F'|' '{printf "  %-12s %s\n", $$1, $$2}'
	@echo "Planned:"
	@for item in $(PLANNED_TARGETS); do printf "  %-14s %s\n" "$${item%%:*}" "$${item##*:}"; done

dev: ## Run the backend and frontend together, installing and deploying what is missing
	./scripts/dev/dev.sh

demo-logins: ## Show the local demo users' passwords, by the key make dev prints beside each email
	@kubectl --context $(CLUSTER) get secret windops-identity-demo-users --namespace=windops-system \
		--output=go-template='{{range $$key, $$value := .data}}{{printf "  %-20s %s\n" $$key ($$value | base64decode)}}{{end}}'

install: ## Install the exact locked development tools
	uv sync --locked

lint: ## Check lint rules and formatting without changing files
	uv run ruff check .
	uv run ruff format --check .

format: ## Apply safe lint fixes and formatting
	uv run ruff check --fix .
	uv run ruff format .

typecheck: ## Run strict type checks
	uv run mypy

test: ## Run the tests
	uv run pytest

chaos: ## Inject every SRS 7.7 fault and check each breaker and fallback (RES-005)
	uv run python -m scripts.checks.resilience.chaos

contracts: ## Lint Protobuf contracts and check for breaking changes
	buf lint $(PROTO_DIR)
	buf format --diff --exit-code $(PROTO_DIR)
	@git rev-parse --verify --quiet "$(CONTRACTS_BASELINE)^{commit}" >/dev/null || \
		{ echo "Baseline $(CONTRACTS_BASELINE) not found. Run: git fetch origin main" >&2; exit 1; }
	@if git cat-file -e "$(CONTRACTS_BASELINE):$(PROTO_DIR)/buf.yaml" 2>/dev/null; then \
		buf breaking $(PROTO_DIR) --against ".git#ref=$(CONTRACTS_BASELINE),subdir=$(PROTO_DIR)"; \
	else \
		echo "No contracts in $(CONTRACTS_BASELINE) yet, so there is nothing to compare."; \
	fi

contracts-gen: ## Generate Python code from the Protobuf contracts
	uv run python -m scripts.generate.contracts

check: lint typecheck contracts test ## Run every check required before a pull request

audit: ## Check locked dependencies for known vulnerabilities
	uv export --quiet --locked --all-groups --no-emit-workspace --format requirements-txt --output-file .venv/audit-requirements.txt
	uv run pip-audit --strict --disable-pip --requirement .venv/audit-requirements.txt

service: ## Create a service from the template: make service NAME=telemetry-service
	@test -n "$(NAME)" || { echo "Usage: make service NAME=telemetry-service" >&2; exit 1; }
	uv run python -m scripts.dev.new_service "$(NAME)" $(if $(DATABASE),--database,)

images: ## Build every image in the cluster, then push, sign and roll out what changed (ADR 0054)
	@eval "$$(minikube -p $(CLUSTER) docker-env --shell bash)"; \
	built=""; \
	for dockerfile in services/*/Dockerfile; do \
		[ -f "$$dockerfile" ] || { echo "No services to build yet."; exit 0; }; \
		service="$$(basename "$$(dirname "$$dockerfile")")"; \
		name="windops-$${service%-service}"; \
		echo "Building $(REGISTRY)/$$name:local"; \
		docker build -q -f "$$dockerfile" -t "$(REGISTRY)/$$name:local" . || exit 1; \
		built="$$built $$name"; \
	done; \
	for dockerfile in mcp-servers/*/Dockerfile; do \
		server="$$(basename "$$(dirname "$$dockerfile")")"; \
		name="windops-mcp-$${server%-mcp}"; \
		echo "Building $(REGISTRY)/$$name:local"; \
		docker build -q -f "$$dockerfile" -t "$(REGISTRY)/$$name:local" . || exit 1; \
		built="$$built $$name"; \
	done; \
	echo "Building $(REGISTRY)/windops-simulator:local"; \
	docker build -q -f simulator/Dockerfile -t $(REGISTRY)/windops-simulator:local . || exit 1; \
	echo "Building $(REGISTRY)/windops-frontend:local"; \
	docker build -q -t $(REGISTRY)/windops-frontend:local frontend || exit 1; \
	built="$$built windops-simulator windops-frontend"; \
	for dockerfile in infrastructure/docker/*/Dockerfile; do \
		name="windops-$$(basename "$$(dirname "$$dockerfile")")"; \
		echo "Building $(REGISTRY)/$$name:local"; \
		docker build -q -t "$(REGISTRY)/$$name:local" "$$(dirname "$$dockerfile")" || exit 1; \
		built="$$built $$name"; \
	done; \
	uv run python -m scripts.setup.publish_images $$built

scaffold-check: ## Generate, build and run a throwaway service to prove the template works
	uv run python -m scripts.checks.foundation.scaffold $(SCAFFOLD_ARGS)

cluster: ## Start the local cluster on Cilium, with SRS 11.4 settings for a 16 GB laptop
	@# Restarting a stopped cluster switches kubectl's context, despite --keep-context, so restore it.
	@previous="$$(kubectl config current-context 2>/dev/null || true)"; \
	minikube start -p $(CLUSTER) --driver=docker --container-runtime=docker \
		--kubernetes-version=v1.35.1 --cpus=6 --memory=10240 --cni=cilium --keep-context || exit 1; \
	minikube -p $(CLUSTER) addons enable metrics-server || exit 1; \
	if [ -n "$$previous" ]; then kubectl config use-context "$$previous" >/dev/null; fi
	@# A new node is NotReady until Cilium starts, which can take minutes; nothing schedules before.
	kubectl --context $(CLUSTER) wait --for=condition=Ready node --all --timeout=600s
	@# The registry make images pushes and signs to (ADR 0054).
	kubectl --context $(CLUSTER) apply --kustomize infrastructure/security/registry
	kubectl --context $(CLUSTER) rollout status deployment/registry --namespace=windops-registry --timeout=600s

cluster-stop: ## Stop the local cluster and free its memory, keeping its data
	minikube stop -p $(CLUSTER) --keep-context-active

cluster-delete: ## Delete the local cluster and all its data
	minikube delete -p $(CLUSTER)

pause-workloads: ## Give the node room: scale the application, MCP and observability workloads to 0, saving their replicas
	uv run python -m scripts.setup.workloads pause

resume-workloads: ## Bring paused workloads back, four at a time, each batch ready before the next
	uv run python -m scripts.setup.workloads resume

cluster-check: ## Deploy a throwaway service to prove the manifests work on the cluster
	uv run python -m scripts.checks.foundation.cluster

infra: ## Create the namespaces, network policies, image signature checks, cert-manager, etcd, data stores, Keycloak and observability
	kubectl --context $(CLUSTER) apply --kustomize $(KUBERNETES_DIR)/base/namespaces
	@# Before any workload, so each starts under default-deny (K8S-001, ADR 0047).
	kubectl --context $(CLUSTER) apply --kustomize $(KUBERNETES_DIR)/base/network
	@# Before any workload of ours, so each must run a signed image (SRS 9.5, ADR 0054). Its
	@# webhook checks each policy, so the policies follow once it is ready.
	kubectl --context $(CLUSTER) apply --kustomize infrastructure/security/policy-controller
	kubectl --context $(CLUSTER) rollout status deployment/policy-controller-webhook --namespace=cosign-system --timeout=300s
	kubectl --context $(CLUSTER) wait --for=condition=Established --timeout=60s crd/clusterimagepolicies.policy.sigstore.dev
	kubectl --context $(CLUSTER) apply --kustomize infrastructure/security/policy-controller/policies
	uv run python -m scripts.setup.apply_settings
	uv run python -m scripts.setup.provision_pki
	kubectl --context $(CLUSTER) apply --kustomize infrastructure/gateway/etcd
	kubectl --context $(CLUSTER) apply --kustomize $(KUBERNETES_DIR)/base/data
	kubectl --context $(CLUSTER) apply --kustomize $(KUBERNETES_DIR)/base/observability
	uv run python -m scripts.setup.provision_postgres
	uv run python -m scripts.setup.provision_nats
	@# After PostgreSQL has Keycloak's database and login.
	kubectl --context $(CLUSTER) apply --kustomize infrastructure/security/keycloak

migrate: ## Run each service's migration Job, once per release, before make services
	uv run python -m scripts.setup.run_migrations

migration: ## Add a migration: make migration PACKAGE=windops_audit MESSAGE="add records"
	@test -n "$(PACKAGE)" -a -n "$(MESSAGE)" || { echo 'Usage: make migration PACKAGE=windops_audit MESSAGE="add records"' >&2; exit 1; }
	uv run python -m windops_migrations new "$(PACKAGE)" --message "$(MESSAGE)"

migrate-check: ## Prove migration Jobs work on the cluster, using a throwaway service
	uv run python -m scripts.checks.foundation.migrations

outbox-check: ## Prove state and events commit together, against real PostgreSQL and JetStream
	uv run python -m scripts.checks.data.outbox

audit-check: ## Prove the Audit Service keeps a tamper-evident record on the cluster
	uv run python -m scripts.checks.data.audit

events-check: ## Prove the event metrics, dashboards and alerts work, using real failures
	uv run python -m scripts.checks.data.events

dead-letters: ## List the messages in the dead-letter stream, without their contents
	uv run python -m scripts.dev.dead_letters

firing: ## List the alerts firing or pending now, each with its runbook (docs/runbooks)
	uv run python -m scripts.dev.prometheus firing

metric: ## Show a Prometheus query's result, read-only: make metric QUERY='windops_outbox_failed > 0'
	uv run python -m scripts.dev.prometheus metric

runbooks-check: ## Run every runbook's read-only Check commands on the cluster, and prove each alert links its runbook (M14.4)
	uv run python -m scripts.checks.foundation.runbooks

identity-seed: ## Create the Keycloak realm, tenants, client and demo users
	uv run python -m scripts.setup.identity_seed

identity-check: ## Prove Keycloak's login, tenant claim and rules on the cluster
	uv run python -m scripts.checks.identity.identity

mfa-check: ## Prove MFA and step-up on the cluster, which takes about 7 minutes
	uv run python -m scripts.checks.identity.mfa

mtls-check: ## Prove mutual TLS on the cluster, including a real certificate renewal
	uv run python -m scripts.checks.identity.mtls

authorization-seed: ## Give the demo users their first roles, after make identity-seed
	uv run python -m scripts.setup.authorization_seed

authorization-check: ## Prove roles, scopes, break-glass and audited denials on the cluster
	uv run python -m scripts.checks.identity.authorization

policy-change-check: ## Prove a change to who may approve waits for a second administrator, or escalates (M10.2b)
	uv run python -m scripts.checks.identity.policy_changes

identity-service-check: ## Prove user management, sessions and MFA status on the cluster
	uv run python -m scripts.checks.identity.identity_service

tenant-seed: ## Record the demo tenants in the Tenant Service, after make identity-seed
	uv run python -m scripts.setup.tenant_seed

asset-seed: ## Record the synthetic demo wind farms, turbines and components, after make migrate
	uv run python -m scripts.setup.asset_seed

asset-check: ## Prove assets: isolation, scoped reads, changes and their events, on the cluster
	uv run python -m scripts.checks.fleet.asset

telemetry-devices: ## Give each demo turbine a device credential, kept in the simulator's Secret
	uv run python -m scripts.setup.telemetry_devices

telemetry-check: ## Prove telemetry ingestion: device credentials, the gateway route, storage
	uv run python -m scripts.checks.fleet.telemetry

simulator-check: ## Prove the simulator streams the whole demo fleet live, and survives a restart
	uv run python -m scripts.checks.fleet.simulator

telemetry-storage-check: ## Prove partitions, live 10-minute summaries, late data and retention
	uv run python -m scripts.checks.fleet.telemetry_storage

cms-check: ## Prove CMS vibration: live features, a worn bearing's signature and raw windows
	uv run python -m scripts.checks.fleet.cms

data-quality-check: ## Prove data-quality labels: one of each problem sent, and labelled
	uv run python -m scripts.checks.fleet.data_quality

snapshot-check: ## Prove reading telemetry and snapshots on the cluster: frozen, verified, held (FR-TEL-006)
	uv run python -m scripts.checks.fleet.snapshot

freshness-check: ## Prove the Data Freshness dashboard and alerts: live, delayed, stale and refused telemetry
	uv run python -m scripts.checks.fleet.freshness

case-check: ## Prove cases: one fault makes one case, cancelled with a reason, and a person's own
	uv run python -m scripts.checks.fleet.cases

maintenance-check: ## Prove the Maintenance Service: plans, validation, submission by a person, and agents held to drafts (M9.1)
	uv run python -m scripts.checks.fleet.maintenance

inventory-check: ## Prove the Inventory Service: parts, compatibility, stock, reservations by a person, and agents held to suggestions (M9.2)
	uv run python -m scripts.checks.fleet.inventory

approval-check: ## Prove the Approval Service: decisions by a person, never an agent, rechecked and failing closed (M10.1)
	uv run python -m scripts.checks.fleet.approval

stale-check: ## Prove the stale rules: inventory and alarm triggers, the rule shown, and re-evaluation as new versions (M10.3)
	uv run python -m scripts.checks.fleet.stale

resume-check: ## Prove step 14: an approval resumes the case's workflow from its checkpoint, and the case is approved (M10.4)
	uv run python -m scripts.checks.fleet.resume

notification-check: ## Prove the Notification Service: who is told what, in the app and by recorded email, with no evidence (M10.5)
	uv run python -m scripts.checks.fleet.notification

verification-check: ## Prove step 15: completed work verified against the rules, and a person closes the case (M10.6)
	uv run python -m scripts.checks.fleet.verification

stale-watch-check: ## Prove the polled stale rules: condition drift and weather, up to 15 minutes (M10.3b)
	uv run python -m scripts.checks.fleet.stale_watch

full-flow-check: ## Prove the Phase 10 gate: a fault to verification, with 0 approval bypasses, no cost (M10.7)
	uv run python -m scripts.checks.fleet.full_flow

fault-case-check: ## Prove the Phase 5 gate: a seeded fault makes one case, with immutable evidence, about 35 minutes
	uv run python -m scripts.checks.fleet.fault_case

policy-check: ## Prove the Policy Service: proposals judged, fail closed, recorded for ever
	uv run python -m scripts.checks.fleet.policy

impact-check: ## Prove the Production Impact Service: estimates with ranges, and Policy judging them
	uv run python -m scripts.checks.fleet.impact

weather-check: ## Prove the Weather Service: a real Open-Meteo forecast, its provenance and freshness
	uv run python -m scripts.checks.fleet.weather

knowledge-seed: ## Ingest the synthetic document set for the demo tenants, after make migrate
	uv run python -m scripts.setup.knowledge_seed

knowledge-check: ## Prove knowledge ingestion: upload controls, metadata, holds and real embeddings in Qdrant
	uv run python -m scripts.checks.fleet.knowledge

retrieval-check: ## Prove retrieval: cited current passages, tenants, scoped permissions and re-indexing
	uv run python -m scripts.checks.fleet.retrieval

research-check: ## Prove web research: real Tavily searches, made generic, recorded, flagged and limited
	uv run python -m scripts.checks.fleet.research

boundary-check: ## Run every Phase 6 boundary test, and pass only at 100%
	uv run python -m scripts.checks.gates.boundaries

weather-outage-check: ## Prove a missing weather input fails closed: provider down, stale, service down
	uv run python -m scripts.checks.fleet.weather_outage

detection-check: ## Prove detection records: the detector finds, freezes evidence, publishes and closes
	uv run python -m scripts.checks.fleet.detection

fault-rules-check: ## Prove fault rules: versioned, audited, changed only by a person, and a dry run
	uv run python -m scripts.checks.fleet.fault_rules

alarm-check: ## Prove alarms: a device raises one, people act on it, the device clears it
	uv run python -m scripts.checks.fleet.alarm

fault-stream-check: ## Prove a seeded fault profile streams into storage with the right labels, about 15 minutes
	uv run python -m scripts.checks.fleet.fault_stream

servicebus-provision: ## Create the Service Bus topics and subscriptions, with your az login (ADR 0006)
	uv run python -m scripts.setup.provision_servicebus

servicebus-check: ## Prove events on a real Service Bus pass the same contract as NATS
	uv run python -m scripts.checks.data.servicebus

autoscaling: ## Regenerate the autoscalers for the production-style example (ADR 0049)
	uv run python -m scripts.generate.autoscaling

network-policies: ## Regenerate the network policies from the calls each workload makes (ADR 0047)
	uv run python -m scripts.generate.network_policies

azure-overlay: ## Regenerate the azure overlay: Workload ID and Key Vault for every workload
	uv run python -m scripts.generate.azure_overlay

azure-monitoring: ## Regenerate Azure Monitor's configuration from the local observability stack
	uv run python -m scripts.generate.azure_monitoring

azure-foundation: ## Regenerate the workloads and Service Bus topology the Azure Bicep loads
	uv run python -m scripts.generate.azure_foundation

azure-plan: ## Show what the Azure deployment would change, creating nothing (COMPUTE=1 adds AKS)
	uv run python -m scripts.setup.azure_deploy plan $(if $(COMPUTE),--compute)

azure-up: ## Create the Azure resources from the Bicep, after asking (docs/azure-plan.md)
	uv run python -m scripts.setup.azure_deploy up

azure-down: ## Delete the Azure compute and stop PostgreSQL, keeping the data: about $19 a month
	uv run python -m scripts.setup.azure_deploy down

azure-destroy: ## Delete every Azure resource and the budget, after asking you to type it
	uv run python -m scripts.setup.azure_deploy destroy

azure-platform: ## Deploy the services onto the Azure cluster, after azure-up (scripts/setup/azure_platform.py)
	uv run python -m scripts.setup.azure_deploy platform

azure-demo: ## Seed the demo on the Azure cluster and start the simulator, after azure-platform (ADR 0063)
	uv run python -m scripts.setup.azure_deploy demo

azure-keys: ## Put provider keys from .env into Key Vault, only those named: KEYS="OPENAI_API_KEY TAVILY_API_KEY"
	@test -n "$(KEYS)" || { echo 'Usage: make azure-keys KEYS="OPENAI_API_KEY TAVILY_API_KEY"' >&2; exit 1; }
	uv run python -m scripts.setup.azure_deploy keys $(KEYS)

azure-prove: ## Prove the Azure platform: nodes, Service Bus, Workload ID, Key Vault, mutual TLS and traces
	uv run python -m scripts.setup.azure_deploy prove

azure-smoke: ## The smoke test on Azure, through the WAF, with Azure Monitor's signals (ADR 0065)
	uv run python -m scripts.setup.azure_deploy smoke

azure-flow: ## The full flow on Azure, a fault to its closure, through the WAF (ADR 0065)
	uv run python -m scripts.setup.azure_deploy flow

azure-migrate: ## Each service's migrations on Azure, before a release
	uv run python -m scripts.setup.azure_deploy migrate

azure-release: ## A rolling release on Azure with no downtime, then a broken one rolled back (ADR 0067)
	uv run python -m scripts.setup.azure_deploy release

azure-stop-postgres: ## Stop Azure PostgreSQL when no cluster uses it, as the daily pipeline does
	uv run python -m scripts.setup.azure_deploy stop-postgres

azure-logs: ## Show the Azure cluster's logs from Log Analytics, even once it is deleted: SINCE=2h POD=windops-audit
	uv run python -m scripts.setup.azure_deploy logs --since "$(or $(SINCE),2h)" $(if $(POD),--pod "$(POD)")

azure-pipeline-roles: ## Let the pipeline grant exactly the roles the Bicep uses, after a new one (asks first)
	uv run python -m scripts.setup.azure_pipeline --refresh-roles

azure-pipeline-identity: ## Create the Azure DevOps pipeline's identity once, from AZURE_PIPELINE_ISSUER and _SUBJECT (docs/azure-devops.md)
	uv run python -m scripts.setup.azure_pipeline $(if $(ISSUER),--issuer "$(ISSUER)") $(if $(SUBJECT),--subject "$(SUBJECT)")

tenant-check: ## Prove tenants, branding and row-level security on the cluster
	uv run python -m scripts.checks.identity.tenant

egress-check: ## Prove each tenant's egress switches: who turns one off, and what stops (EGR-002)
	uv run python -m scripts.checks.identity.egress

cross-tenant-check: ## Attack every data path across tenants, in PostgreSQL and each API
	uv run python -m scripts.checks.identity.cross_tenant

edge-check: ## Prove the gateway serves only HTTPS, and exposes only Keycloak's sign-in pages
	uv run python -m scripts.checks.edge.edge

openapi: ## Write Web BFF's OpenAPI document to docs/api
	uv run python -m scripts.generate.openapi

readme-screens: ## Capture the README's console screens in a real browser, and compose docs/assets/console-tour.png
	uv run python -m scripts.generate.console_screens

readme-art: ## Draw the README's diagrams and its investigation animation into docs/assets/readme
	uv run python -m scripts.generate.readme_art

readme-demo: ## Edit the README's demo video from its recording: title, chapters, step bar and end card
	uv run python -m scripts.generate.demo_edit

readme-video: ## Record the README's demo video in a real browser, cut it with ffmpeg, and make its cover
	uv run python -m scripts.generate.console_video

pentest: ## Attack the edge and the services as an outsider and an operator: forged tokens, injection, hidden paths (M14.1)
	uv run python -m scripts.checks.edge.pentest

signing-check: ## Prove only images signed by make images run in the windops namespaces (M14.2)
	uv run python -m scripts.checks.edge.signing

backup: ## Back up every database and Qdrant collection now, and copy it off the node into backups/
	uv run python -m scripts.setup.backup backup

backups: ## List the backups, on the cluster and in backups/
	uv run python -m scripts.setup.backup list

restore: ## Restore a backup, pausing what uses it: make restore BACKUP=20261202T020000Z [ONLY="windops_asset"]
	@test -n "$(BACKUP)" || { echo 'Usage: make restore BACKUP=20261202T020000Z [ONLY="windops_asset ..."]' >&2; exit 1; }
	uv run python -m scripts.setup.backup restore "$(BACKUP)" $(ONLY)

backup-check: ## Prove backups are taken, copied off the node, and restore exactly, on the real data (M14.3)
	uv run python -m scripts.checks.data.backup

bff-check: ## Prove Web BFF on the cluster, with a real login through the gateway
	uv run python -m scripts.checks.edge.web_bff

gateway-policy-check: ## Prove the gateway's token checks, CORS and per-address limits
	uv run python -m scripts.checks.edge.gateway_policy

token-exchange-check: ## Prove token exchange for agents with a real login (SEC-008)
	uv run python -m scripts.checks.identity.token_exchange

agent-identity-check: ## Prove agent identities: delegations, 120-second agent tokens, agents only read and draft (M8.5)
	uv run python -m scripts.checks.identity.agent_identity

mcp-check: ## Prove MCP tool tokens, schemas, limits, audit and wrapping with a real login (M7.5)
	uv run python -m scripts.checks.identity.mcp_tokens

mcp-servers-check: ## Prove the Documentation, Tavily, Weather, Filesystem and PostgreSQL MCP servers (M7.6)
	uv run python -m scripts.checks.fleet.mcp_servers

frontend-test: ## Lint, type-check, test and build the frontend, as CI does
	cd frontend && npm ci --no-audit --no-fund && npm run lint && npm run typecheck && npm test && npm run build && npm run audit

frontend-check: ## Sign in through a real browser, and see the branded, role-aware shell
	uv run python -m scripts.checks.consoles.frontend

admin-api-check: ## Prove the administrator console's API through the gateway, with real logins
	uv run python -m scripts.checks.consoles.admin_api

platform-api-check: ## Prove the Platform console's API: tenants, branding views and break-glass
	uv run python -m scripts.checks.consoles.platform_api

security-check: ## Prove the Security dashboard and alerts have data, from real refusals
	uv run python -m scripts.checks.consoles.security

data-tls-check: ## Prove every data store accepts only TLS, including a real renewal
	uv run python -m scripts.checks.data.data_tls

postgres-provision: ## Create each service's PostgreSQL database and login, limited to its share of connections
	uv run python -m scripts.setup.provision_postgres

connection-budget: ## Show each login's share of PostgreSQL's connections, and fail if they do not fit (ADR 0056)
	uv run python -m scripts.setup.connection_budget

connections-check: ## Prove each PostgreSQL login is held to its share, and the shares fit, on the cluster (M14.3b)
	uv run python -m scripts.checks.data.connections

postgres-check: ## Prove PostgreSQL isolates services and keeps data on the cluster
	uv run python -m scripts.checks.data.postgres

redis-check: ## Prove Redis isolates services and handles an outage on the cluster
	uv run python -m scripts.checks.data.redis_cache

qdrant-check: ## Prove Qdrant needs a key and keeps its vectors on the cluster
	uv run python -m scripts.checks.data.qdrant

nats-check: ## Prove JetStream keeps events, limits publishers and dead-letters on the cluster
	uv run python -m scripts.checks.data.nats_jetstream

secrets: ## Create local secrets from an ignored file, generating it the first time
	uv run python -m scripts.setup.local_secrets

observability-forward: ## Reach Grafana at http://127.0.0.1:3000
	kubectl --context $(CLUSTER) port-forward --namespace=windops-observability service/windops-grafana 3000:3000

observability-check: ## Prove logs, traces, metrics and dashboards work on the cluster
	uv run python -m scripts.checks.foundation.observability

logs: ## Follow a workload's logs: make logs NAME=windops-telemetry
	@test -n "$(NAME)" || { echo "Usage: make logs NAME=windops-telemetry" >&2; exit 1; }
	kubectl --context $(CLUSTER) logs --all-namespaces --follow --selector=app.kubernetes.io/name=$(NAME)

services: ## Deploy the gateway and services, using the chosen overlay, then load the gateway's routes
	uv run python -m scripts.setup.apply_settings
	kubectl --context $(CLUSTER) apply --kustomize $(KUBERNETES_DIR)/overlays/$(OVERLAY)
	@# Every workload's pods ready, so what follows can reach them; a new cluster pulls each image
	@# first. Not condition=Available: a new one-replica Deployment that may lose one has it at once.
	@# The simulator is ready once its turbines have device credentials, which make seed-demo gives.
	@for workload in $$(kubectl --context $(CLUSTER) get deployments --all-namespaces \
		--output=jsonpath='{range .items[*]}{.metadata.namespace}/{.metadata.name}{" "}{end}'); do \
		case "$$workload" in */windops-simulator) continue ;; esac; \
		kubectl --context $(CLUSTER) rollout status "deployment/$${workload#*/}" \
			--namespace="$${workload%%/*}" --timeout=900s >/dev/null || exit 1; \
	done; echo "Every Deployment is ready"
	@# The gateway's routes and certificates live in its etcd, which starts empty on a new cluster.
	uv run python -m scripts.setup.gateway_routes

config: ## Put the WINDOPS_ settings from .env into the cluster, and restart what reads them
	uv run python -m scripts.setup.apply_settings

sample-check: ## Prove two services work together on the cluster, through the gateway
	uv run python -m scripts.checks.foundation.sample

alerts-check: ## Prove every SRS 10.3 alert is loaded and routed by severity and owner, end to end (M13.7)
	uv run python -m scripts.checks.foundation.alerts

capacity: ## Measure each workload's steady CPU and memory for the capacity record: MINUTES=10 (M13.6)
	uv run python -m scripts.checks.scale.capacity --minutes $(or $(MINUTES),10)

load-test: ## Measure telemetry, investigations, gateway limits and scaling on the cluster: SCENARIO=telemetry (M13.5)
	uv run python -m scripts.checks.scale.load --scenario $(or $(SCENARIO),all)

autoscaling-check: ## Prove gRPC calls spread across replicas, and an autoscaler adds them under load (M13.4)
	uv run python -m scripts.checks.foundation.autoscaling

phase-1-gate: ## Check the Phase 1 exit gate on the cluster
	uv run python -m scripts.checks.gates.phase_1

phase-2-gate: ## Check the Phase 2 exit gate on the cluster
	uv run python -m scripts.checks.gates.phase_2

phase-3-gate: ## Check the Phase 3 exit gate on the cluster: every check, about 40 minutes
	uv run python -m scripts.checks.gates.phase_3

phase-4-gate: ## Check the Phase 4 exit gate on the cluster: a seeded fault, then every check, about an hour
	uv run python -m scripts.checks.gates.phase_4

phase-5-gate: ## Check the Phase 5 exit gate on the cluster: a fault makes one case, then every check, about 50 minutes
	uv run python -m scripts.checks.gates.phase_5

phase-6-gate: ## Check the Phase 6 exit gate on the cluster: boundaries, weather failing closed, every check
	uv run python -m scripts.checks.gates.phase_6

citation-check: ## Prove results carry citations and provenance, and permissions hold, through MCP (M7.7)
	uv run python -m scripts.checks.gates.citations

phase-7-gate: ## Check the Phase 7 exit gate on the cluster: citations, provenance, permissions, every check
	uv run python -m scripts.checks.gates.phase_7

vendor-check: ## Confirm Claude through LangChain and Deep Agents, LangSmith and its Sandbox (M8.1)
	uv run python -m scripts.checks.agents.vendor

runtime-check: ## Prove agent runs as queued jobs: two replicas, one stalled mid-run, the run carried on (M8.2)
	uv run python -m scripts.checks.agents.runtime

workflow-check: ## Prove the investigation graph: a worker killed mid-run, resumed from its last checkpoint (M8.4)
	uv run python -m scripts.checks.agents.workflow

agent-tools-check: ## Prove WindOps MCP and each agent's allowlist, with real agent tokens and services (M8.6)
	uv run python -m scripts.checks.agents.tools

team-check: ## Rehearse the investigation team on the cluster: real team, tools and tokens, no Claude, no cost (M8.7)
	uv run python -m scripts.checks.agents.team

planner-check: ## Prove step 12: the Maintenance Planner's proposal and one draft work order, rehearsed and dry run, no cost (M9.3)
	uv run python -m scripts.checks.agents.planner

agent-denial-check: ## Prove an agent drafts, and every attempt to submit or reserve as an agent is denied and audited, no cost (M9.5)
	uv run python -m scripts.checks.agents.denials

trace-check: ## Prove agent traces reach LangSmith complete, and only redacted: a planted secret never leaves (M8.9)
	uv run python -m scripts.checks.agents.trace

sandbox-check: ## Prove the Agent Sandbox Adapter: registered tasks, limits, no credentials or network, recorded in the trace (M8.10)
	uv run python -m scripts.checks.agents.sandbox

phase-8-gate: ## The Phase 8 exit gate: make phase-8-gate MODE=stand_in (free), or MODE=claude SPEND=yes once approved
	@test -n "$(MODE)" || { echo "Usage: make phase-8-gate MODE=stand_in|claude [SPEND=yes]" >&2; exit 2; }
	uv run python -m scripts.checks.agents.phase8_gate --mode $(MODE) $(if $(filter yes,$(SPEND)),--spend,)

phase-9-gate: ## Check the Phase 9 exit gate on the cluster: agents draft and never submit or reserve, then every check, no cost
	uv run python -m scripts.checks.gates.phase_9

phase-10-gate: ## Check the Phase 10 exit gate on the cluster: a fault to verification with 0 approval bypasses, then every check, no cost
	uv run python -m scripts.checks.gates.phase_10

browser-coverage-check: ## After make frontend-check, prove every SRS 4.11 screen was covered on a desktop and a phone, as every role (M11.8)
	uv run python -m scripts.checks.consoles.coverage

acceptance: ## Final acceptance: every SRS 13.1 criterion proved again on the cluster, the full flow and the rehearsed SRS 10.7 gates, no Claude cost (M14.7)
	uv run python -m scripts.checks.gates.acceptance

phase-14-gate: ## Check the Phase 14 exit gate after a clean bootstrap: no critical findings, then the smoke and end-to-end tests and the phase's checks
	uv run python -m scripts.checks.gates.phase_14

phase-13-gate: ## Check the Phase 13 exit gate on the cluster: breakers, independent scaling, capacity, then every Phase 13 check
	uv run python -m scripts.checks.gates.phase_13

phase-12-gate: ## Check the Phase 12 exit gate on the cluster, rehearsed at no cost; PAID_PLAN=1 prints the deferred paid gate instead
	uv run python -m scripts.checks.gates.phase_12 $(if $(PAID_PLAN),--paid-plan,)

phase-11-gate: ## Check the Phase 11 exit gate on the cluster: role-based browser tests cover every SRS 4.11 screen, then every Phase 11 check
	uv run python -m scripts.checks.gates.phase_11

comma := ,
regression: ## Run the regression set on the cluster, scored deterministically: make regression [SCENARIO=id,id] (M8.12)
	uv run python -m scripts.evaluation.regression $(foreach id,$(subst $(comma), ,$(SCENARIO)),--scenario $(id)) $(if $(BENCHMARK),--benchmark,) $(if $(REPORT),--report,)

scenarios: ## Check the regression dataset, register it with the Evaluation Service and sync it to LangSmith (M12.2)
	uv run python -m scripts.evaluation.pipeline

scenarios-lock: ## Record a new dataset version's content hash in its manifest (M12.2)
	uv run python -m scripts.evaluation.pipeline --lock

eval: ## The evaluation gate: a split, held out by default, as a job, then its report and the SRS 10.7 gates (M12.8)
	uv run python -m scripts.evaluation.regression --split $(or $(SPLIT),held_out) --report $(if $(BENCHMARK),--benchmark,)

eval-report: ## A finished evaluation job's report and gates again, at no cost: make eval-report JOB=evj_...
	uv run python -m scripts.evaluation.report --job $(JOB)

live-suite: ## Run the live suite now, real Tavily and weather through the platform, and show its checks (M12.6b)
	uv run python -m scripts.evaluation.live

evaluation-check: ## Prove the Evaluation Service: datasets, jobs, fail-closed outcomes and benchmarks, no cost (M12.1)
	uv run python -m scripts.checks.agents.evaluation

progress-check: ## Prove live progress: an investigation through the gateway, streamed, dropped and resumed, left for review (M8.11)
	uv run python -m scripts.checks.agents.progress

claude-check: ## Prove the Claude policy with real calls through the runtime: models, caching, costs, budgets (M8.3)
	uv run python -m scripts.checks.agents.claude

claude-policy-lock: ## Record the Claude policy's hash for its version, after changing it (LLM-001)
	uv run python -m windops_claude.lock

route-sweep: ## Call every Web BFF route as callers who must be refused, and require each to be
	uv run python -m scripts.checks.edge.route_sweep

gateway: ## Deploy the API gateway
	kubectl --context $(CLUSTER) apply --kustomize services/api-gateway/deploy

gateway-routes: ## Apply the gateway's routes
	uv run python -m scripts.setup.gateway_routes

gateway-forward: ## Reach the gateway at https://localhost:9443, the address Keycloak's pages use
	kubectl --context $(CLUSTER) port-forward --namespace=windops-system service/windops-gateway 9443:443

gateway-check: ## Prove the gateway works on the cluster, using a throwaway service
	uv run python -m scripts.checks.foundation.gateway

seed-demo: ## Seed the demo: roles, tenants, assets, devices, documents, and a fault case in each demo tenant, rehearsed (M14.5)
	uv run python -m scripts.setup.demo_seed

smoke-test: ## Check the platform in a few minutes: health, a real login, gRPC, the demo cases, live data and alerts (M14.5)
	uv run python -m scripts.checks.smoke

clean: ## Remove WindOps workloads and namespaces, keeping the cluster
	kubectl --context $(CLUSTER) delete --kustomize $(KUBERNETES_DIR)/overlays/$(OVERLAY) --ignore-not-found

define planned_target
$(firstword $(subst :, ,$(1))):
	@echo "make $(firstword $(subst :, ,$(1))) is not built yet. Module $(lastword $(subst :, ,$(1))) delivers it (docs/phases/README.md)." >&2
	@exit 1
endef

$(foreach item,$(PLANNED_TARGETS),$(eval $(call planned_target,$(item))))
