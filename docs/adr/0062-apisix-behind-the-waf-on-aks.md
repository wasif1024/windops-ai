# ADR 0062: APISIX and the console on AKS, behind Application Gateway's WAF

**Status:** Accepted, 2026-12-05, for Phase 15 step 4.

## Context

Phase 4A created Application Gateway WAF v2 in Prevention mode, with a public address and a certificate Key Vault
signs itself for it. Its backend is `10.40.7.250` over HTTPS, as `windops-gateway.windops-system.svc`, trusting only
the internal CA. Until now nothing listened there, so App Gateway showed its backend as unhealthy.

Locally, APISIX is the only way in (SRS 9.5): it serves the console, Keycloak's pages and the API, checks tokens,
and keeps its routes, plugin settings and certificate in its etcd, which `make gateway-routes` fills through the
Admin API with a key from a local file.

## Decision

**APISIX runs on AKS as locally, with its Service an internal Azure load balancer at `10.40.7.250`,** in the nodes'
subnet. It runs APISIX's own image, pinned by its digest, as locally; every other image is ours, from Container
Registry.

**Its admin key is made once and kept in Key Vault,** where the gateway's SecretProviderClass reads it. Its routes,
plugin settings and certificate are loaded after every deploy by the local code, in a process whose settings name the
AKS cluster and the public address, so the token issuer and the allowed origin are that address. The gateway's
certificate, from the internal CA, already names `windops-gateway.windops-system.svc`; that name is added to the
names APISIX serves it for, as App Gateway sends it.

**The console runs on AKS too.** It reads no secret and calls only through the gateway, so it has no Entra identity.

**The simulator waits for step 5.** It is ready only once its turbines have device credentials, which the demo seed
makes.

**The public certificate stays self-signed for now.** A domain of our own, with a certificate a browser trusts, is the
open part of M15.1. Until then a browser warns once.

## Consequences

- Prove goes in through the public address, as a browser would: App Gateway finds APISIX healthy; the console, its
  settings and Keycloak answer through the WAF; the API wants a token; plain HTTP is redirected to HTTPS; and the WAF
  refuses a script injection. It trusts the public certificate alone, read from Key Vault.
- The network policies of ADR 0061 already allowed the gateway in from outside and out only to its routes' backends.
- App Gateway's backend is healthy from this step on, so its health alert means something.
