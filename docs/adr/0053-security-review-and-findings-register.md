# ADR 0053: A threat model, a findings register, and an internal penetration test

**Status:** Accepted, 2026-12-02, for M14.1.

## Context

SRS 10.7 forbids releasing with an unresolved critical security finding. M14.1 asks for a threat model, a review,
and an independent penetration test (NCA AICG-1), with every finding resolved or recorded. Phases 3 to 13 built many
security checks, but there was no threat model tying them to the threats they answer, no single list of findings,
and nothing attacking the edge the way an outsider would.

## Decision

**The threat model walks each trust boundary.**
- [docs/security/threat-model.md](../security/threat-model.md) uses STRIDE for the platform and the OWASP Top 10 for
  LLM applications for the agents. Each threat names what stops it and the check that proves it.

**Every finding goes in one register, with a severity and a status.**
- [docs/security/findings.md](../security/findings.md) keeps them, with CVSS v3.1 bands for severity.
- Each status is resolved, with its proof; accepted, with its reason and what would change it; or open.
- M14.8's gate requires no critical finding unresolved.

**`make pentest` attacks what the other checks do not.**
- **At the edge:** forged tokens (unsigned, key confusion, malformed, oversized), injection payloads in queries,
  paths and bodies, reflected script, hidden files, the gateway's and Keycloak's management interfaces, TRACE,
  oversized bodies, and security headers on every answer.
- **Past the gateway:** forged internal identities, signed with the wrong key, expired or missing, sent straight at a
  service over mutual TLS.

**The scanners run in the review, beside those on every pull request.**
- Bandit for the Python code, and Trivy for the rendered manifests.
- Their findings are triaged into the register, false positives included, with the reason each is not a finding.

**The independent test is M14.1b.** It needs an outside tester. [Its scope](../security/penetration-test-scope.md)
is ready, and the register keeps it open until it is done.

## Consequences

- The review found one high finding and three mediums. The high one: Prometheus could act on nodes through the
  kubelet's proxy. All four are resolved or accepted with reasons. There are no critical findings.
- HSTS, `nosniff` and, for the API, a deny-all CSP and `no-store` are now on every answer, from the route loader, so
  no route can leave them out.
- A new route, dependency or manifest is reviewed by the same scans in CI, and `make pentest` before a release.
