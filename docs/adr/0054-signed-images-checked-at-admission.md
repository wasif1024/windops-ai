# ADR 0054: Signed images, checked at admission, from the cluster's own registry

**Status:** Accepted, 2026-12-02, for M14.2.

## Context

SRS 9.5 asks for signed images and pinned dependencies. Before M14.2, most of the supply chain was already pinned:

- GitHub Actions by commit;
- every base image and third-party image by digest;
- Python by `uv.lock`, the frontend by `package-lock.json`.

Our own images were the gap. All 33 were built straight into the node's Docker as `windops-<name>:local`, with no
digest and no signature, and nothing stopped a pod from running any image at all. Trivy reported the latter as
KSV-0125, finding F-10.

Signing needs a registry: a signature is stored beside its image, by digest. Locally there was none, and Minikube's
registry addon cannot work here: it reaches the node through `hostPort`, which this cluster's Cilium does not
support (no kube-proxy replacement, no portmap chaining).

## Decision

**The cluster has its own registry, and images are named by it.**
- It runs [`registry` 3.0.0](../../infrastructure/security/registry/registry.yaml), pinned by digest, in
  `windops-registry`, with a volume so it keeps its images.
- It uses the node's network, so the node's Docker reaches it as `localhost:5000`. Docker accepts plain HTTP only
  for `localhost`. This is the one privileged setting it has, and its namespace says so.
- Every image of ours is `localhost:5000/windops-<name>:local`, in every manifest and in the service template.
- `make cluster` starts it. Nothing is ever pushed outside the cluster.

**`make images` builds, pushes, signs, and rolls out what changed.**
- It builds as before, in the node's Docker, then runs
  [`scripts/setup/publish_images.py`](../../scripts/setup/publish_images.py) on everything it built.
- That pushes each image and signs its digest with cosign. The key pair is local: generated on first use into
  git-ignored files under `infrastructure/minikube/`, with a random password.
- Cosign reaches the registry through a port-forward, so it signs as `localhost:5000/<name>`, the name pods use.
- No transparency log is written to, and no certificate is requested, as the key never leaves the workstation.
- Signatures use cosign's `.sig` tag format, which the policy controller reads.

**Sigstore's policy controller refuses anything else.**
- Version 0.13.1, [rendered from its Helm chart](../../infrastructure/security/policy-controller/policy-controller.yaml)
  and kept unchanged. Our changes are a Kustomize patch: the restricted Pod Security profile, and a sidecar.
- The sidecar is a read-only nginx answering `localhost:5000` inside the controller's pod. It forwards to the
  registry, so the controller reads images by the same name as the node. Without it, the controller would need the
  node's network, where its port 8443 collides with the API server's.
- `windops-system`, `windops-application` and `windops-mcp` opt in with the label `policy.sigstore.dev/include`.
  Those are the namespaces that run our images.
- [Two policies](../../infrastructure/security/policy-controller/policies/policies.yaml) apply:
  - `localhost:5000/**` must be signed by our key, whose public half `make secrets` puts in `cosign-system`.
  - APISIX and etcd, the only third-party images in those namespaces, pass, each by its exact digest. A test keeps
    the policy and the manifests in step. A pattern such as `apache/apisix**` would be wrong: it also admitted
    `apache/apisix-dashboard`, which `make signing-check` caught.
- Any image no policy matches is refused. The webhooks fail closed.
- `make infra` installs the controller before any workload of ours, and its policies once it is ready.

**A workload is pinned to a digest when applied.** The controller resolves each tag when it admits a Deployment,
so a restart alone would start the old image again. So after signing, `make images` points each running workload
at its new digest. Only what changed rolls out, where before every rebuild needed a restart.

## Consequences

- An unsigned image, one signed by another key, or one from anywhere else cannot start in our namespaces. That is
  proven on the cluster by `make signing-check`, and F-10 is resolved.
- **The controller is now on the path of every pod in those namespaces.** If it is down, no new pod starts there.
  That is the cost of failing closed; it runs with limits and a disruption budget, and recovers as any Deployment.
- The registry has no login. A pod outside the windops namespaces, which deny all traffic, could reach it on the
  node and push an image, but not sign one, so nothing it pushes can run in them. The key is the control, not the
  registry.
- The registry holds a second copy of each image's layers. They are compressed and mostly shared, so 2 to 3 GB.
  Probe images from the checks stay in it, with only their own few layers.
- `make secrets` runs after `make images` in SRS 11.4's order, so `make images` generates the key pair and
  `make secrets` publishes it. `make dev` now follows the same order.
- In Azure, Phase 15 signs in the pipeline, keeps images in Azure Container Registry, and verifies with the same
  controller or Azure Policy. A keyless signature from the pipeline's identity would replace the local key.
