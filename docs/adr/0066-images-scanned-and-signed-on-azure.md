# ADR 0066: Every image scanned and signed on Azure, and AKS runs nothing else

**Status:** Accepted, 2026-12-07, for Phase 15 step 6 (M15.3).

## Context

Locally, `make images` signs each image with a key on the workstation, and Sigstore's policy controller refuses any
pod in the windops namespaces whose image is not signed by it ([ADR 0054](0054-signed-images-checked-at-admission.md)).
On Azure, until now, the pipeline built and pushed 31 images to Azure Container Registry with no signature, and AKS
ran whatever it was given. The namespaces already carried the opt-in label, but no controller read it.

Nothing scanned those images either. The pull request's image scan covers one example image built from the service
template, not the images a release is made of.

Sigstore's keyless signing, where a short-lived certificate names the pipeline's identity, does not accept Azure
DevOps identities. So the key has to be kept somewhere, and Key Vault is where every other secret of the deployment
is.

## Decision

**Each image is scanned before it is pushed.** The Platform stage builds each image, then
[`scripts/setup/azure_signing.py`](../../scripts/setup/azure_signing.py) runs Trivy on it, refusing any high or
critical vulnerability that has a fix, as the pull request's scan does. A refused image is never pushed, and the stage
fails naming it. Trivy's database is fetched once a run, and the scans read it four at a time.

**Key Vault signs each digest, and the key never leaves it.**
- The key, `windops-image-signing`, is EC P-256, created in the existing vault the first time, not exportable. It
  survives the cluster, as the vault does.
- Cosign signs each pushed digest with `azurekms://`: it sends the digest to Key Vault, which signs it, asked as the
  Azure CLI's signed-in identity, the pipeline's own. No private key is ever on the agent.
- As locally, the signature uses the `.sig` tag format, and nothing goes to the public transparency log.
- The admins, the pipeline and the operator, are given Key Vault Crypto Officer on the vault to create the key and
  sign with it.
- Trivy 0.76.2 and cosign 3.1.4, each at least two weeks old, are downloaded in the Platform stage and checked
  against their published SHA-256 before they run.

**The same controller and policies run on AKS.**
- The controller is installed right after the network policies, before any workload of ours, so every one of them
  is admitted by it. Its policies follow once it is ready, as `make infra` does.
- Our images are matched by `<registry>.azurecr.io/**`, signed by the vault's key, whose public half is put in
  `cosign-system` as locally. APISIX and etcd still pass only at their pinned digests. Anything else is refused.
- The local registry sidecar is left out. The controller reads Azure Container Registry as its own Entra identity,
  `id-windops-image-policy`, by Workload ID, with AcrPull on the registry and nothing else.

**Prove checks it.** In each opted-in namespace, a server-side dry run of a pod on one of our images is admitted,
and one on an image from outside our registry is refused. A dry run passes through the admission webhooks without
starting anything.

### The first run

Key Vault made the key, and 29 images were scanned, pushed and signed. Then the scan refused the console's image:
its base, the newest `nginx-unprivileged` Alpine image, predates Alpine's fixes to musl, zlib, libxslt and BusyBox's
`ssl_client`. The console's Dockerfile now runs `apk upgrade` on that base, as root, then drops back to its
unprivileged user. Its base stays pinned by digest; only Alpine's own fixes are taken at build time.

Keycloak's image, scanned next, would have been refused too, and no Keycloak image passes: 26.8.1 has fixable
OpenJDK, sqlite and Guava findings, 26.8.2-3 still sqlite and Guava, and 26.8.2-4, Keycloak's rebuild of the same
release on a refreshed base, only Guava, which Keycloak has not upgraded yet. So:

- **Keycloak moves to 26.8.2-4**, pinned by digest, though it is younger than the two weeks base images otherwise
  wait. That rule guards against a compromised new release; this is the vendor's rebuild of a release we would
  take anyway, to pick up its base's security fixes.
- **The one Guava CVE is an exception**, in `infrastructure/docker/keycloak/keycloak.trivyignore.yaml`, for that
  exact package and Keycloak's image only. Each exception must give its reason and an expiry date; the scan refuses
  the image once one has passed, without relying on Trivy to honour it, so it is looked at again by the end of
  January 2027. No other image takes an exceptions file.

## Consequences

- An unsigned image, one signed by another key, or one from anywhere else cannot start in the windops namespaces on
  AKS, as locally (SRS 9.5).
- A release cannot reach the registry with a fixable high or critical vulnerability. A new CVE in a base image stops
  the pipeline until the base image or package is updated; that is the intent.
- The controller is on the path of every pod in those namespaces, and fails closed. If it is down, no new pod starts
  there, as locally.
- Key Vault signing costs a fraction of a cent a run. The scans add a few minutes to the Platform stage, whose limit
  goes from 60 to 75 minutes.
- Key Vault Crypto Officer is a new role in the Bicep, so the pipeline's role-granting condition must name it:
  `make azure-pipeline-roles`, added here, rewrites that condition from the Bicep, after asking, and is run once
  before the first run with this change.
- Images in the registry from before this change are unsigned. Only the commit being deployed is ever used, so none
  of them runs again.
