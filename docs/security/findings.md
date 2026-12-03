# Findings register

Every security finding, from the [threat model](threat-model.md), M14.1's review, `make pentest`, the scanners, and
the independent penetration test when it is done. SRS 10.7: **0 unresolved critical findings before release.**

Severity follows CVSS v3.1 bands. Status is **resolved** (fixed, with its proof), **accepted** (a known limit, with
its reason and what would change it) or **open**.

| Critical | High | Medium | Low | Open |
| --- | --- | --- | --- | --- |
| 0 | 1, resolved | 3: 1 resolved, 2 accepted | 7: 5 resolved, 2 accepted | 1, the independent test |

## Findings

| ID | Severity | Finding | Status |
| --- | --- | --- | --- |
| F-01 | Medium | Every service signs and checks internal identities with one shared key, so a compromised service could forge a user's identity to another | **Accepted.** Mutual TLS proves which service calls, network policy limits which services can call which, and every call is audited. Per-service keys, or Keycloak tokens all the way through, would remove it, and belong with a production deployment |
| F-02 | High | Prometheus's role allowed `nodes/proxy`, which reaches the whole kubelet API, not only metrics: with it, a compromised Prometheus could act on any node (Trivy KSV-0047) | **Resolved.** Prometheus reads each kubelet's `/metrics/cadvisor` directly, with only `nodes/metrics`. The kubelet's self-signed certificate is not verified locally; on AKS, managed Prometheus collects it instead |
| F-03 | Medium | No HSTS on the console or the API, so a first visit could be downgraded to HTTP | **Resolved.** The gateway sets HSTS and `nosniff` on every route, and on API routes a deny-all Content-Security-Policy and `no-store`. A test keeps every route so; `make pentest` checks it live |
| F-04 | Low | The `Server` header named the gateway's exact version, APISIX 3.19.0 | **Resolved.** `enable_server_tokens: false`; `make pentest` checks it |
| F-05 | Low | A source file held literal bidirectional Unicode controls, invisible in review: the class of "Trojan Source" (Bandit B613) | **Resolved.** The prompt-injection filter in `shared/mcp` now writes them as escape sequences |
| F-06 | Low | fluent-bit ran without a seccomp profile (Trivy KSV-0104) | **Resolved.** `RuntimeDefault`, as every other workload |
| F-07 | Low | The LangSmith Sandbox's data plane is allowed by DNS pattern, `*.langchain.com`, as its address is only known at run time | **Accepted** until the next live sandbox run confirms the host, in the paid session after the last phase (ADR 0047) |
| F-08 | Medium | fluent-bit runs as root, with host paths and `DAC_READ_SEARCH`, to read every container's log files (Trivy KSV-0012, 0022, 0023, 0118) | **Accepted.** It is how a node log collector works. It is read-only on the host paths, drops every other capability, and reaches only Loki. On AKS, Azure Monitor's agent replaces it |
| F-09 | Low | The gateway's root filesystem is writable, as APISIX writes its nginx configuration at start (Trivy KSV-0014) | **Accepted.** It runs as non-root, drops every capability, and its admin API listens only inside the pod |
| F-10 | Low | Images come from registries no admission policy restricts (Trivy KSV-0125) | **Resolved.** Every base and third-party image is pinned by digest. Our images come only from the cluster's registry, signed; the policy controller refuses anything else in the windops namespaces (ADR 0054). `make signing-check` proves it |
| F-11 | — | The independent penetration test NCA AICG-1 calls for has not been done | **Open.** It needs an outside tester: [scope and rules of engagement](penetration-test-scope.md). M14.1b |
| F-12 | Low | A member of one tenant could name another tenant's pending role change on the platform confirm or decline route: the Authorization Service looked it up before asking who called, so its answer told whether the change existed, and its state. Nothing could be decided, and change IDs are random. Found by M14.7's route sweep | **Resolved.** Anyone but a Platform Administrator is refused before any lookup; a test proves a real change and a made-up one get the same refusal, and `route-sweep` checks the routes live |

## Reviewed and not findings

| Tool | Raised | Why it is not a finding |
| --- | --- | --- |
| Bandit B608 | String-built SQL in Telemetry's partition upkeep | Table names and dates come from code-defined partition specs, never from input |
| Bandit B104 | Binding to all interfaces | Pods must listen on their pod address; network policy decides who may reach it |
| Bandit B108 | `/tmp` in the Sandbox adapter | It is inside a sandbox deleted after each task |
| Trivy KSV-01010 | "Sensitive content" in 30 ConfigMaps | It matched `PORT` in setting names, and the gateway's `admin_key`, which is a placeholder filled from a Secret |
| `make pentest` | A path with `../` answers 200 HTML | The gateway normalizes it outside `/api`, to the console's own page; nothing is read |

## How each was found

| Source | Run | Result |
| --- | --- | --- |
| `make pentest` | 2 December 2026 | Every attack refused, after F-03 and F-04 were fixed |
| Bandit, medium and above, 436 files | 2 December 2026 | F-05, and the three reviewed above |
| Trivy config, the rendered manifests | 2 December 2026 | F-02, F-06, F-08, F-09, F-10 |
| Response headers through the gateway | 2 December 2026 | F-03, F-04 |
| CodeQL, secret scanning, `pip-audit`, `npm audit`, image scans | Every pull request | Nothing open; the frontend's `cross-spawn` and `minimatch` advisories were fixed in #178 |
