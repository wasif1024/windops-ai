# Threat model

The threats to WindOps AI, by trust boundary, each with what stops it and how that is proven. Written for M14.1
(SRS 10.7, NCA AICG-1), with STRIDE for the platform and the OWASP Top 10 for LLM applications (2025) for the
agents. Residual risks and anything found are in the [findings register](findings.md).

## What is protected

| Asset | Why it matters |
| --- | --- |
| Each tenant's operational data: turbines, telemetry, alarms, cases, evidence | Another tenant, or anyone outside, must never read or change it (SEC-007, DAT-005) |
| Maintenance decisions and approvals | Only a person with no hand in the work may approve it; an agent never may (SEC-009) |
| The audit trail | Must be complete and tamper-evident, as the record of who did what (SEC-010) |
| Credentials: Keycloak, database logins, the internal signing key, provider API keys, device tokens | Each opens part of the platform, or spends money |
| Model spend | An attacker or a runaway agent could spend a tenant's budget |
| Tenant data sent to providers | Leaves the platform; each tenant decides each path (EGR-001, EGR-002) |

## Who might attack

- **Outside, with no account:** anyone who reaches the gateway.
- **A signed-in user acting beyond their role,** or into another tenant.
- **A compromised or malicious device,** with its device token.
- **Content an agent reads:** a document, a web page or a provider's answer carrying instructions.
- **A compromised workload in the cluster,** reaching for its neighbours.
- **A poisoned dependency or image,** through the supply chain.

## Trust boundaries and STRIDE

### 1. The internet to the gateway

| Threat | Stopped by | Proven by |
| --- | --- | --- |
| **Spoofing:** a forged or unsigned token | OIDC tokens checked at the gateway and again at Web BFF: signature, issuer, expiry, a tenant claim. `alg: none`, key confusion and malformed tokens are refused | `make bff-check`, `make gateway-policy-check`, `make pentest` |
| **Tampering:** injection in queries and bodies | Every Web BFF route validates its input against its schema; services use bound SQL parameters; no answer reflects input as HTML | `make pentest`, `make route-sweep` |
| **Information disclosure:** banners, hidden files, management interfaces | No server version; frontend serves only its build; the gateway's admin API listens only inside its pod; only Keycloak's sign-in pages are routed | `make pentest`, `make edge-check` |
| **Denial of service:** floods | Per-address limits at the gateway, per-user and per-device limits behind it, 1 MiB bodies, in-flight limits | `make load-test SCENARIO=gateway`, ADR 0050 |
| **Downgrade:** plain HTTP, stale TLS | HTTPS only, TLS 1.2+, HSTS on every answer | `make edge-check`, `make pentest` |

### 2. The gateway to Web BFF and the services

| Threat | Stopped by | Proven by |
| --- | --- | --- |
| **Elevation of privilege:** a user calls what their role forbids | Deny by default; every route classed; the Authorization Service decides each call, scoped to wind farm and turbine | `make route-sweep`, `make authorization-check` |
| **Cross-tenant access** | The tenant comes from the verified token, never the request; forced row-level security in every database | `make cross-tenant-check` (153 tables, 20 API attempts) |
| **Repudiation** | Every change audited, with actor and on-behalf-of, in a hash chain | `make audit-check` |
| **Changes without a second factor** | Step-up MFA for every administrative change (SEC-003) | `make mfa-check`, `make admin-api-check` |

### 3. Between services

| Threat | Stopped by | Proven by |
| --- | --- | --- |
| **Spoofing a service** | Mutual TLS with certificates from the internal CA, renewed by cert-manager | `make mtls-check` |
| **Spoofing a user to a service** | A signed internal identity on every call, short-lived; wrong key, expired or missing is refused | `make mtls-check`, `make pentest` |
| **A compromised workload moving sideways** | Default-deny network policy; each workload reaches only what it calls (ADR 0047) | `make cluster-check`, `make network-policies` |
| **Residual:** one signing key shared by every service | A compromised service could forge a user's identity to another | Finding F-01 |

### 4. Services to data stores

| Threat | Stopped by | Proven by |
| --- | --- | --- |
| **Tampering or disclosure** in transit | TLS on PostgreSQL, Redis, NATS and Qdrant | `make data-tls-check` |
| **One service reading another's data** | A database and login per service; Redis and NATS scoped by prefix and account | `make postgres-check`, `make nats-check` |
| **A stolen password** | Network policy admits only the workloads with that store's Secret (ADR 0047) | `make cluster-check` |
| **Loss** | Nightly backups of every database and collection, copied off the node by `make backup`, each checked against its checksums before a restore (ADR 0055) | `make backup-check` |

### 5. Agents, MCP servers and tools (OWASP LLM Top 10, 2025)

| Threat | Stopped by | Proven by |
| --- | --- | --- |
| **LLM01 Prompt injection,** direct and through tool results | External content wrapped and marked as untrusted, control characters stripped; an agent that reads the web has no write tools; prompt-injection scenarios for every tool that returns external content | Phase 12's governance datasets, `make regression` |
| **LLM02 Sensitive information disclosure** | Redaction before LangSmith; generic queries to Tavily; each tenant's egress switches | `make trace-check`, `make research-check`, `make egress-check` |
| **LLM05 Improper output handling** | Structured output validated against its schema before use; findings cite evidence | Phase 12 gates: 100% valid output |
| **LLM06 Excessive agency** | Agents draft and never approve; per-agent tool allowlists; agent tokens scoped per tool and audience | `make agent-tools-check`, `make agent-denial-check` |
| **LLM10 Unbounded consumption** | Token and cost budgets per run and tenant; tool-call limits; breaker on Claude | `make claude-check`, ADR 0046 |
| **Code execution** | Only registered Sandbox tasks, in LangSmith Sandbox, with no credentials or network | `make sandbox-check` |

### 6. Outbound to providers

| Threat | Stopped by | Proven by |
| --- | --- | --- |
| **Data sent where it should not go** | Egress only to named endpoints by DNS name (EGR-001); a switch per tenant per path (EGR-002) | `make network-policies`, `make egress-check` |
| **A provider's answer as an attack** | Treated as untrusted data; research flagged and advisory only | `make research-check` |
| **Residual:** the sandbox's data plane is matched by pattern | Confirmed at the next live sandbox run | Finding F-07 |

### 7. Devices

| Threat | Stopped by | Proven by |
| --- | --- | --- |
| **A device sending for another turbine or tenant** | Each token bound to one tenant and turbine; mismatches refused and recorded | `make telemetry-check` |
| **A device flooding** | 600 requests a minute per device; in-flight limit | `make load-test SCENARIO=gateway`, ADR 0050 |

### 8. Kubernetes and delivery

| Threat | Stopped by | Proven by |
| --- | --- | --- |
| **A container escaping or escalating** | Non-root, read-only root filesystems, all capabilities dropped, seccomp, Pod Security `restricted` where workloads are ours | `make cluster-check`, Trivy (this review) |
| **Workloads reading the Kubernetes API** | No service mounts a token; only Prometheus, kube-state-metrics and fluent-bit may, read-only, and Prometheus reads node metrics, never the node proxy | Trivy (this review), `tests/test_observability_stack.py` |
| **A poisoned dependency** | Locked dependencies, `pip-audit` and `npm audit` on every pull request, CodeQL, secret scanning | CI |
| **A tampered image** | Images built from pinned bases and scanned, then signed by `make images`; the policy controller admits only signed images, or the gateway's two pinned third-party ones, in the windops namespaces (ADR 0054) | `make signing-check`, `tests/test_supply_chain.py` |
