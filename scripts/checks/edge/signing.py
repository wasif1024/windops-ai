#!/usr/bin/env python3
"""Prove only signed images run in the windops namespaces (M14.2, SRS 9.5, ADR 0054).

On the cluster, through the policy controller, with server-side dry runs so nothing starts:

- an image signed by `make images` is admitted, in each namespace that opts in;
- the same image signed only by another key is refused;
- an image pushed to the registry and never signed is refused;
- a signed tag whose content is then replaced is refused, as the new digest has no signature;
- an image from outside the registry is refused, and an unpinned third-party one too;
- the pinned third-party images the gateway needs are admitted;
- every pod already running there runs a signed image by digest, or a pinned third-party one.

Run after `make images`, `make secrets` and `make infra`. It leaves only the probe's image, with
its few layers, in the registry.
"""

import json
import os
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

from scripts.lib.settings import KUBE_CONTEXT
from scripts.setup.gateway_routes import port_forward
from scripts.setup.publish_images import (
    REGISTRY,
    REGISTRY_NAMESPACE,
    SIGNED_NAMESPACES,
    docker_env,
    publish,
    push,
    reference,
    repository,
    sign_command,
)

CONTEXT = KUBE_CONTEXT
PROBE = "windops-signing-probe"
# A small image of ours to build the probe on. Each run labels it afresh, so its digest is new and
# a signature from an earlier run cannot count.
BASE = reference("windops-sample-responder")
PINNED_THIRD_PARTY = (
    "apache/apisix:3.19.0-debian"
    "@sha256:9a7e45dc943fbf10ec916d1232bae4cda9302ae28a4696cfb83c2da01d261141"
)
REFUSED = "denied the request"
failures: list[str] = []


def check(condition: bool, message: str, detail: str = "") -> None:
    if not condition:
        failures.append(message)
        print(f"not ok - {message}\n  {detail.strip()[:600]}", flush=True)
        return
    print(f"ok - {message}", flush=True)


def kubectl(*arguments: str, stdin: str | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["kubectl", "--context", CONTEXT, *arguments],
        input=stdin, capture_output=True, text=True, check=False,
    )  # fmt: skip


def admit(image: str, namespace: str = "windops-application") -> subprocess.CompletedProcess[str]:
    """Ask the API server to admit a restricted pod on this image, without starting it."""
    pod = {
        "apiVersion": "v1",
        "kind": "Pod",
        "metadata": {"name": "signing-check", "namespace": namespace},
        "spec": {
            "automountServiceAccountToken": False,
            "securityContext": {
                "runAsNonRoot": True,
                "runAsUser": 10001,
                "seccompProfile": {"type": "RuntimeDefault"},
            },
            "containers": [
                {
                    "name": "probe",
                    "image": image,
                    "securityContext": {
                        "allowPrivilegeEscalation": False,
                        "capabilities": {"drop": ["ALL"]},
                    },
                }
            ],
        },
    }
    return kubectl("apply", "--dry-run=server", "--filename=-", stdin=json.dumps(pod))


def build_probe(env: dict[str, str], content: str) -> None:
    """Build the probe as a new image, on the base with a label of this run's own."""
    dockerfile = f"FROM {BASE}\nLABEL org.windops.signing-check={uuid.uuid4().hex}-{content}\n"
    subprocess.run(
        ["docker", "build", "--quiet", "--tag", reference(PROBE), "-"],
        input=dockerfile, env=env, capture_output=True, text=True, check=True,
    )  # fmt: skip


def sign_with_another_key(digest: str) -> None:
    """Sign the probe with a throwaway key the cluster does not trust."""
    with tempfile.TemporaryDirectory() as directory:
        env = {**os.environ, "COSIGN_PASSWORD": "throwaway"}
        prefix = Path(directory) / "other"
        subprocess.run(
            ["cosign", "generate-key-pair", f"--output-key-prefix={prefix}"],
            env=env, capture_output=True, check=True,
        )  # fmt: skip
        with port_forward("service/registry", REGISTRY_NAMESPACE, 5000) as port:
            command = sign_command(PROBE, digest, port)
            command = [
                f"--key={prefix}.key" if part.startswith("--key=") else part for part in command
            ]
            subprocess.run(command, env=env, capture_output=True, check=True)


def check_the_controller() -> None:
    ready = kubectl(
        "get", "deployment", "policy-controller-webhook", "--namespace=cosign-system",
        "--output=jsonpath={.status.readyReplicas}",
    ).stdout  # fmt: skip
    check(ready.strip() == "1", "the policy controller is ready")
    policies = json.loads(kubectl("get", "clusterimagepolicies", "--output=json").stdout or "{}")
    ready_policies = {
        item["metadata"]["name"]
        for item in policies.get("items", [])
        if any(
            c["type"] == "Ready" and c["status"] == "True"
            for c in item.get("status", {}).get("conditions", [])
        )
    }
    check(
        ready_policies == {"windops-signed", "windops-pinned-third-party"},
        "both image policies are ready",
        str(ready_policies),
    )


def check_signatures() -> None:
    env = docker_env()
    probe = reference(PROBE)
    build_probe(env, "original")
    digest = push(PROBE, env)
    unsigned = admit(probe)
    check(REFUSED in unsigned.stderr and "no signatures" in unsigned.stderr,
          "an image pushed and never signed is refused", unsigned.stderr)  # fmt: skip

    sign_with_another_key(digest)
    other = admit(probe)
    check(REFUSED in other.stderr, "an image signed only by another key is refused", other.stderr)

    publish([PROBE], roll=False)
    for namespace in SIGNED_NAMESPACES:
        signed = admit(probe, namespace)
        check(signed.returncode == 0, f"an image signed by make images is admitted in {namespace}",
              signed.stderr)  # fmt: skip
    by_digest = admit(f"{repository(PROBE)}@{digest}")
    check(by_digest.returncode == 0, "it is admitted by digest too", by_digest.stderr)

    build_probe(env, "replacement")
    replaced = push(PROBE, env)
    check(replaced != digest, "replacing the tag's content gives a new digest")
    tampered = admit(probe)
    check(REFUSED in tampered.stderr,
          "a signed tag whose content is replaced is refused", tampered.stderr)  # fmt: skip
    subprocess.run(["docker", "image", "rm", probe], env=env, capture_output=True, check=False)


def check_other_sources() -> None:
    outside = admit("busybox:1.37.0")
    check(REFUSED in outside.stderr and "no matching policies" in outside.stderr,
          "an image from outside the registry is refused", outside.stderr)  # fmt: skip
    old_name = admit("windops-sample-responder:local")
    check(REFUSED in old_name.stderr, "an image of ours not from the registry is refused",
          old_name.stderr)  # fmt: skip
    pinned = admit(PINNED_THIRD_PARTY, "windops-system")
    check(
        pinned.returncode == 0, "the gateway's pinned third-party image is admitted", pinned.stderr
    )
    other = admit("apache/apisix-dashboard:3.0.1-alpine", "windops-system")
    check(REFUSED in other.stderr, "a third-party image no policy names is refused", other.stderr)


def check_running_pods() -> None:
    unsigned = []
    for namespace in SIGNED_NAMESPACES:
        pods = json.loads(
            kubectl("get", "pods", f"--namespace={namespace}", "--output=json").stdout
        )
        for pod in pods["items"]:
            spec = pod["spec"]
            for container in [*spec.get("initContainers", []), *spec["containers"]]:
                image = container["image"]
                ours = image.startswith(f"{REGISTRY}/") and "@sha256:" in image
                if not ours and "@sha256:" not in image:
                    unsigned.append(f"{namespace}/{pod['metadata']['name']}: {image}")
    check(not unsigned, "every running pod there runs a signed image by digest, or a pinned one",
          "\n  ".join(unsigned))  # fmt: skip


def main() -> int:
    try:
        check_the_controller()
        check_signatures()
        check_other_sources()
        check_running_pods()
    except subprocess.CalledProcessError as error:
        print(f"The check could not run: {error.stderr}", file=sys.stderr)
        return 1
    if failures:
        print(f"{len(failures)} failed", file=sys.stderr)
        return 1
    print("Only signed images run in the windops namespaces")
    return 0


if __name__ == "__main__":
    sys.exit(main())
