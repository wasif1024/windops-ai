"""Every image of ours on Azure is scanned, then signed, and AKS runs nothing else (ADR 0066).

SRS 9.5, M15.3. Locally `make images` signs with a key on the workstation, and Sigstore's policy
controller refuses any unsigned image in the windops namespaces (ADR 0054). On Azure the same
controller and the same policies do the same, with three differences:

- **The key is in Key Vault**, an EC P-256 key that cannot be exported. The pipeline asks Key Vault
  to sign each digest, through cosign's `azurekms://` provider, signed in as itself. No private
  key is ever on the agent. Its public half goes to the controller, as locally.
- **Each image is scanned before it is pushed:** Trivy refuses one with a high or critical
  vulnerability that has a fix, as the pull request's image scan does. Nothing unscanned reaches
  the registry under a release's tag.
- **The controller reads Azure Container Registry as its own Entra identity**, by Workload ID, with
  AcrPull and nothing else. The local registry sidecar is left out.

The policies are the local ones, with our images matched by the registry's name. APISIX and etcd,
the two third-party images in those namespaces, still pass only at their pinned digests.
"""

import datetime
import json
import os
import subprocess
import tempfile
import threading
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import yaml

from scripts.setup.azure_deploy import AzureError, az
from scripts.setup.local_secrets import IMAGE_SIGNING_SECRET
from scripts.setup.publish_images import SIGNED_NAMESPACES

REPOSITORY = Path(__file__).resolve().parents[2]
CONTROLLER = REPOSITORY / "infrastructure" / "security" / "policy-controller"
POLICIES = CONTROLLER / "policies"
NAMESPACE = "cosign-system"
ACCOUNT = "policy-controller-webhook"
LOCAL_GLOB = "localhost:5000/**"
# The local sidecar that reads the cluster's registry as localhost:5000 (ADR 0054).
SIDECAR = "registry-reader"
KEY = "windops-image-signing"
SEVERITIES = "HIGH,CRITICAL"

Kubectl = Callable[..., str]
Apply = Callable[[list[dict[str, Any]]], None]


# ------------------------------------------------------------------------------------- the key


def key_reference(vault: str) -> str:
    return f"azurekms://{vault}.vault.azure.net/{KEY}"


def ensure_key(vault: str) -> None:
    """Create the signing key the first time. It stays, with the vault, across clusters."""
    try:
        az("keyvault", "key", "show", "--vault-name", vault, "--name", KEY, "--query", "key.kid")
    except AzureError:
        print(f"Creating the image signing key {KEY} in Key Vault", flush=True)
        az("keyvault", "key", "create", "--vault-name", vault, "--name", KEY, "--kty", "EC",
           "--curve", "P-256", "--ops", "sign", "verify", "--protection", "software",
           "--exportable", "false")  # fmt: skip


def public_key(vault: str) -> str:
    """The key's public half, as PEM, for the controller."""
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "cosign.pub"
        az("keyvault", "key", "download", "--vault-name", vault, "--name", KEY,
           "--encoding", "PEM", "--file", str(path))  # fmt: skip
        return path.read_text()


# ------------------------------------------------------------------------ scan, push and sign

# Trivy's database is fetched once, then read by the scans that run side by side.
_database = threading.Lock()
_fetched = False


def fetch_database() -> None:
    global _fetched
    with _database:
        if not _fetched:
            subprocess.run(["trivy", "image", "--quiet", "--download-db-only"], check=True)
            _fetched = True


def scan_command(reference: str, exceptions: Path | None = None) -> list[str]:
    """A refusal for any high or critical vulnerability that has a fix, as CI's image scan. An
    image may name a file of exceptions, each with its reason and an expiry date."""
    return [
        "trivy", "image", "--quiet", "--scanners=vuln", f"--severity={SEVERITIES}",
        "--ignore-unfixed", "--exit-code=1", "--skip-db-update", "--cache-backend=memory",
        "--format=table", *([f"--ignorefile={exceptions}"] if exceptions else []), reference,
    ]  # fmt: skip


def lapsed(exceptions: Path, today: datetime.date | None = None) -> list[str]:
    """The exceptions past their expiry date. Trivy may still honour one, so the scan checks."""
    today = today or datetime.datetime.now(datetime.UTC).date()
    entries = (yaml.safe_load(exceptions.read_text()) or {}).get("vulnerabilities") or []
    found = []
    for entry in entries:
        expiry = entry.get("expired_at")
        if not isinstance(expiry, datetime.date) or not entry.get("statement"):
            found.append(f"{entry.get('id')} (it needs a statement and an expired_at date)")
        elif expiry <= today:
            found.append(f"{entry['id']} (expired {expiry})")
    return found


def scan(reference: str, exceptions: Path | None = None) -> None:
    if exceptions and (expired := lapsed(exceptions)):
        raise AzureError(
            f"{reference}'s scan exceptions need review before it is pushed: {', '.join(expired)}"
            f" in {exceptions.name}"
        )
    fetch_database()
    scanned = subprocess.run(
        scan_command(reference, exceptions), capture_output=True, text=True, check=False
    )
    if scanned.returncode != 0:
        raise AzureError(
            f"{reference} has a fixable high or critical vulnerability, so it is not pushed:\n"
            f"{scanned.stdout[-4000:]}{scanned.stderr[-1000:]}"
        )


def pushed_digest(reference: str, repo_digests: Sequence[str]) -> str:
    """The digest the registry gave the image, from Docker's RepoDigests."""
    repository = reference.rsplit(":", 1)[0]
    for item in repo_digests:
        if item.startswith(f"{repository}@"):
            return item.removeprefix(f"{repository}@")
    raise AzureError(f"{reference} has no digest from its registry: was it pushed?")


def push(reference: str) -> str:
    """Push the image, and return its digest."""
    subprocess.run(["docker", "push", "--quiet", reference], check=True, stdout=subprocess.DEVNULL)
    inspected = subprocess.run(
        ["docker", "image", "inspect", "--format", "{{json .RepoDigests}}", reference],
        capture_output=True, text=True, check=True,
    )  # fmt: skip
    return pushed_digest(reference, json.loads(inspected.stdout))


def sign_command(reference: str, digest: str, vault: str) -> list[str]:
    repository = reference.rsplit(":", 1)[0]
    return [
        "cosign", "sign", "--yes", f"--key={key_reference(vault)}",
        # A key of our own: no Fulcio certificate, and nothing in the public transparency log.
        "--tlog-upload=false", "--use-signing-config=false",
        # The .sig tag format, which the policy controller reads, as locally.
        "--new-bundle-format=false",
        f"--sign-container-identity={repository}",
        f"{repository}@{digest}",
    ]  # fmt: skip


def sign(reference: str, digest: str, vault: str) -> None:
    # Key Vault signs, asked as the Azure CLI's signed-in identity: the pipeline's own.
    signed = subprocess.run(
        sign_command(reference, digest, vault),
        env={**os.environ, "AZURE_AUTH_METHOD": "cli"},
        capture_output=True, text=True, check=False,
    )  # fmt: skip
    if signed.returncode != 0:
        raise AzureError(f"Could not sign {reference}: {signed.stderr.strip()[-1000:]}")


def publish(reference: str, vault: str, exceptions: Path | None = None) -> str:
    """Scan the built image, push it, sign its digest, and return the digest."""
    scan(reference, exceptions)
    digest = push(reference)
    sign(reference, digest, vault)
    return digest


# ---------------------------------------------------------------------------- the controller


def controller_documents(
    rendered: Callable[[Path], list[dict[str, Any]]], client_id: str
) -> list[dict[str, Any]]:
    """The local controller's documents, without the local registry's sidecar, reading Azure
    Container Registry as its own Entra identity."""
    documents = []
    for document in rendered(CONTROLLER):
        kind, name = document["kind"], document["metadata"]["name"]
        if kind == "ConfigMap" and name == SIDECAR:
            continue
        if kind == "ServiceAccount" and name == ACCOUNT:
            annotations = document["metadata"].setdefault("annotations", {})
            annotations["azure.workload.identity/client-id"] = client_id
        if kind == "Deployment" and name == ACCOUNT:
            template = document["spec"]["template"]
            template["metadata"].setdefault("labels", {})["azure.workload.identity/use"] = "true"
            spec = template["spec"]
            spec["containers"] = [c for c in spec["containers"] if c["name"] != SIDECAR]
            spec["volumes"] = [v for v in spec.get("volumes", []) if SIDECAR not in v["name"]]
        documents.append(document)
    return documents


def policy_documents(
    rendered: Callable[[Path], list[dict[str, Any]]], registry: str
) -> list[dict[str, Any]]:
    """The local policies, with our images matched by the registry's name."""
    documents = rendered(POLICIES)
    for document in documents:
        for image in document["spec"]["images"]:
            if image.get("glob") == LOCAL_GLOB:
                image["glob"] = f"{registry}.azurecr.io/**"
    return documents


def key_secret(pem: str) -> dict[str, Any]:
    return {
        "apiVersion": "v1", "kind": "Secret", "type": "Opaque",
        "metadata": {"name": IMAGE_SIGNING_SECRET, "namespace": NAMESPACE},
        "stringData": {"cosign.pub": pem},
    }  # fmt: skip


def install(
    vault: str, registry: str, client_id: str, kubectl: Kubectl, apply: Apply,
    rendered: Callable[[Path], list[dict[str, Any]]],
) -> None:  # fmt: skip
    """Before any workload of ours: from then on, each must run a signed image. Its webhook
    checks each policy, so the policies follow once it is ready, as `make infra` does."""
    apply(controller_documents(rendered, client_id))
    kubectl("rollout", "status", f"deployment/{ACCOUNT}", f"--namespace={NAMESPACE}",
            "--timeout=300s")  # fmt: skip
    kubectl("wait", "--for=condition=Established", "--timeout=60s",
            "crd/clusterimagepolicies.policy.sigstore.dev")  # fmt: skip
    apply([key_secret(public_key(vault))])
    apply(policy_documents(rendered, registry))


# -------------------------------------------------------------------------------------- proof

UNSIGNED = "mcr.microsoft.com/azurelinux/base/core:3.0"
PROBE = "windops-signing-probe"
# What the policy controller's webhook answers when it refuses an image.
REFUSED_BY = "policy.sigstore.dev"


def probe_overrides(image: str) -> str:
    """A pod the restricted Pod Security profile admits, so only its image can refuse it."""
    return json.dumps({"spec": {
        "securityContext": {"runAsNonRoot": True, "runAsUser": 10001,
                            "seccompProfile": {"type": "RuntimeDefault"}},
        "containers": [{"name": PROBE, "image": image, "securityContext": {
            "allowPrivilegeEscalation": False, "capabilities": {"drop": ["ALL"]}}}],
    }})  # fmt: skip


def admitted(kubectl: Kubectl, namespace: str, image: str) -> tuple[bool, str]:
    """Whether a pod on this image would be admitted, asked of the API server without creating
    it: a server-side dry run passes through the admission webhooks."""
    try:
        kubectl("run", PROBE, f"--namespace={namespace}", f"--image={image}",
                f"--overrides={probe_overrides(image)}", "--restart=Never",
                "--dry-run=server", "--output=name")  # fmt: skip
    except AzureError as error:
        return False, str(error)
    return True, ""


def prove(registry: str, image: str, kubectl: Kubectl, check: Callable[[bool, str], None]) -> None:
    """Our signed image is admitted in each opted-in namespace, and an unsigned one is refused,
    by the policy controller."""
    for namespace in SIGNED_NAMESPACES:
        allowed, why = admitted(kubectl, namespace, image)
        check(allowed, f"A signed image of ours is admitted in {namespace} {why}".rstrip())
        refused, why = admitted(kubectl, namespace, UNSIGNED)
        check(
            not refused and REFUSED_BY in why,
            f"An image from outside {registry}.azurecr.io is refused in {namespace} "
            f"{'' if REFUSED_BY in why else why}".rstrip(),
        )
