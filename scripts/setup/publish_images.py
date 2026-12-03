#!/usr/bin/env python3
"""Push the cluster's images to its registry, sign them, and roll out what changed (ADR 0054).

    uv run python -m scripts.setup.publish_images windops-alarm windops-asset ...

SRS 9.5. `make images` builds each image as localhost:5000/<name>:local in the node's Docker, then
runs this. For each image it:

1. pushes it to the cluster's registry, which the node's Docker reaches as localhost:5000;
2. signs its digest with the local cosign key, through a port-forward, as
   localhost:5000/<name>, the name the policy controller checks;
3. points each workload already running it at the new digest, so only what changed rolls out.

The policy controller refuses any pod in the windops namespaces whose image is not signed by this
key. It pins each workload to a digest when it is applied, which is why step 3 is needed: a
restart alone would start the old image again.

The key pair is generated here the first time, into git-ignored files, and `make secrets` gives
the controller its public half. Nothing is published outside the cluster, and no transparency log
is written to, as the key is local.
"""

import json
import os
import secrets
import subprocess
import sys
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

from scripts.lib.settings import KUBE_CONTEXT
from scripts.setup.gateway_routes import port_forward

CONTEXT = KUBE_CONTEXT
REPOSITORY = Path(__file__).resolve().parents[2]
LOCAL_DIRECTORY = REPOSITORY / "infrastructure" / "minikube"
REGISTRY = "localhost:5000"
REGISTRY_NAMESPACE = "windops-registry"
REGISTRY_MANIFEST = REPOSITORY / "infrastructure" / "security" / "registry"
TAG = "local"
KEY_PREFIX = LOCAL_DIRECTORY / "secrets.local.cosign"
PRIVATE_KEY = KEY_PREFIX.with_suffix(".cosign.key")
PUBLIC_KEY = KEY_PREFIX.with_suffix(".cosign.pub")
PASSWORD_FILE = KEY_PREFIX.with_suffix(".cosign.env")
# The namespaces whose pods must run signed images, labelled policy.sigstore.dev/include.
SIGNED_NAMESPACES = ("windops-system", "windops-application", "windops-mcp")


class PublishError(RuntimeError):
    pass


def reference(name: str) -> str:
    """The tag an image is built and deployed under: localhost:5000/windops-alarm:local."""
    return f"{REGISTRY}/{name}:{TAG}"


def repository(name: str) -> str:
    return f"{REGISTRY}/{name}"


def password(path: Path = PASSWORD_FILE) -> str:
    for line in path.read_text().splitlines():
        if line.startswith("password="):
            return line.removeprefix("password=")
    raise PublishError(f"{path.name} has no password. Delete it and the key pair, and run again")


def ensure_signing_key() -> bool:
    """Create the cosign key pair if needed. Return whether it was created."""
    if PRIVATE_KEY.exists() and PUBLIC_KEY.exists():
        return False
    if PRIVATE_KEY.exists() or PUBLIC_KEY.exists():
        raise PublishError(
            f"Only half of the key pair exists. Remove {KEY_PREFIX.name}.* to start again"
        )
    if not PASSWORD_FILE.exists():
        PASSWORD_FILE.touch(mode=0o600)
        PASSWORD_FILE.write_text(f"password={secrets.token_urlsafe(32)}\n")
    subprocess.run(
        ["cosign", "generate-key-pair", f"--output-key-prefix={KEY_PREFIX}"],
        env={**os.environ, "COSIGN_PASSWORD": password()},
        capture_output=True, text=True, check=True,
    )  # fmt: skip
    PRIVATE_KEY.chmod(0o600)
    return True


def docker_env() -> dict[str, str]:
    """The environment that points Docker at the node's daemon."""
    output = subprocess.run(
        ["minikube", "-p", CONTEXT, "docker-env", "--shell", "bash"],
        capture_output=True, text=True, check=True,
    ).stdout  # fmt: skip
    env = dict(os.environ)
    for line in output.splitlines():
        if line.startswith("export "):
            key, _, value = line.removeprefix("export ").partition("=")
            env[key] = value.strip('"')
    return env


def digest_from(repo_digests: Iterable[str], name: str) -> str:
    """The digest the registry gave the image, from Docker's RepoDigests."""
    prefix = f"{repository(name)}@"
    for item in repo_digests:
        if item.startswith(prefix):
            return item.removeprefix(prefix)
    raise PublishError(f"{reference(name)} has no digest from {REGISTRY}: was it pushed?")


def push(name: str, env: dict[str, str]) -> str:
    """Push the image from the node's Docker, and return its digest."""
    pushed = subprocess.run(
        ["docker", "push", "--quiet", reference(name)],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if pushed.returncode != 0:
        raise PublishError(f"Could not push {reference(name)}: {pushed.stderr.strip()}")
    inspected = subprocess.run(
        ["docker", "image", "inspect", "--format", "{{json .RepoDigests}}", reference(name)],
        env=env, capture_output=True, text=True, check=True,
    )  # fmt: skip
    return digest_from(json.loads(inspected.stdout), name)


def sign_command(name: str, digest: str, local_port: int) -> list[str]:
    """Sign through the port-forward, under the name the cluster knows the image by."""
    return [
        "cosign", "sign", "--yes",
        f"--key={PRIVATE_KEY}",
        # A local key: no Fulcio certificate and no public transparency log.
        "--tlog-upload=false", "--use-signing-config=false",
        # The .sig tag format, which the policy controller reads.
        "--new-bundle-format=false",
        "--allow-http-registry",
        f"--sign-container-identity={repository(name)}",
        f"127.0.0.1:{local_port}/{name}@{digest}",
    ]  # fmt: skip


def sign(name: str, digest: str, local_port: int) -> None:
    signed = subprocess.run(
        sign_command(name, digest, local_port),
        env={**os.environ, "COSIGN_PASSWORD": password()},
        capture_output=True, text=True, check=False,
    )  # fmt: skip
    if signed.returncode != 0:
        raise PublishError(f"Could not sign {name}: {signed.stderr.strip()[-1000:]}")


def kubectl(*arguments: str) -> str:
    return subprocess.run(
        ["kubectl", "--context", CONTEXT, *arguments], capture_output=True, text=True, check=True
    ).stdout


def stale_containers(
    workloads: dict[str, Any], name: str, digest: str
) -> list[tuple[str, str, str]]:
    """(namespace, deployment, container) for each container on this image, at another digest."""
    wanted = f"{repository(name)}@{digest}"
    found = []
    for item in workloads.get("items", []):
        metadata, spec = item["metadata"], item["spec"]["template"]["spec"]
        if metadata["namespace"] not in SIGNED_NAMESPACES:
            continue
        for container in [*spec.get("initContainers", []), *spec["containers"]]:
            image = container["image"]
            # The policy controller pins a tag to its digest on admission: name:local@sha256:...
            on_image = image == reference(name) or image.startswith(
                (f"{repository(name)}@", f"{reference(name)}@")
            )
            if on_image and image != wanted:
                found.append((metadata["namespace"], metadata["name"], container["name"]))
    return found


def roll_out(published: dict[str, str]) -> list[str]:
    """Point each running Deployment at its images' new digests. Return the ones changed."""
    workloads = json.loads(kubectl("get", "deployments", "--all-namespaces", "--output=json"))
    changed = []
    for name, digest in published.items():
        for namespace, deployment, container in stale_containers(workloads, name, digest):
            kubectl(
                "set", "image", f"deployment/{deployment}", f"--namespace={namespace}",
                f"{container}={repository(name)}@{digest}",
            )  # fmt: skip
            changed.append(f"{namespace}/{deployment}")
    return changed


def ensure_registry() -> None:
    """Apply the registry, which `make cluster` does too, so a cluster made before it works."""
    kubectl("apply", f"--kustomize={REGISTRY_MANIFEST}")
    kubectl(
        "rollout",
        "status",
        "deployment/registry",
        f"--namespace={REGISTRY_NAMESPACE}",
        "--timeout=180s",
    )


def publish(names: Sequence[str], *, roll: bool = True) -> dict[str, str]:
    """Push and sign each image, built as localhost:5000/<name>:local. Return each digest."""
    if ensure_signing_key():
        print(
            f"Created the signing key pair, {PRIVATE_KEY.name} and {PUBLIC_KEY.name}."
            " Run: make secrets"
        )
    ensure_registry()
    env = docker_env()
    published = {name: push(name, env) for name in names}
    with port_forward("service/registry", REGISTRY_NAMESPACE, 5000) as local_port:
        for name, digest in published.items():
            sign(name, digest, local_port)
            print(f"Signed {repository(name)}@{digest[:19]}")
    if roll:
        for workload in roll_out(published):
            print(f"Rolling out {workload}")
    return published


def main(arguments: Sequence[str] = sys.argv[1:]) -> int:
    if not arguments:
        print("Usage: python -m scripts.setup.publish_images windops-alarm ...", file=sys.stderr)
        return 2
    try:
        publish(list(arguments))
    except (PublishError, subprocess.CalledProcessError) as error:
        detail = error.stderr if isinstance(error, subprocess.CalledProcessError) else error
        print(f"Could not publish the images: {detail}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
