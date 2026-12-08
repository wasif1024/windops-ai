"""SRS 9.5: what runs is pinned, and what we build is signed and checked (M14.2, ADR 0054)."""

import fnmatch
import re
import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts.setup import publish_images
from scripts.setup.local_secrets import IMAGE_SIGNING_SECRET
from scripts.setup.publish_images import (
    REGISTRY,
    SIGNED_NAMESPACES,
    digest_from,
    reference,
    sign_command,
    stale_containers,
)

ROOT = Path(__file__).resolve().parent.parent
POLICY_CONTROLLER = ROOT / "infrastructure" / "security" / "policy-controller"
OURS = re.compile(rf"^{re.escape(REGISTRY)}/(windops-[a-z0-9-]+):local$")
DIGEST = re.compile(r"@sha256:[0-9a-f]{64}$")
# Every directory whose YAML deploys something, locally or in CI.
MANIFEST_GLOBS = (
    "services/*/deploy/*.yaml",
    "mcp-servers/*/deploy/*.yaml",
    "frontend/deploy/*.yaml",
    "simulator/deploy/*.yaml",
    "infrastructure/**/*.yaml",
)


def render(path: Path) -> list[dict[str, Any]]:
    result = subprocess.run(
        ["kubectl", "kustomize", str(path)], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stderr
    return [document for document in yaml.safe_load_all(result.stdout) if document]


def manifest_files() -> list[Path]:
    found = {path for pattern in MANIFEST_GLOBS for path in ROOT.glob(pattern)}
    return sorted(path for path in found if path.name != "kustomization.yaml")


def kustomization(path: Path) -> dict[str, Any]:
    """The nearest kustomization above a file, which sets its namespace and may pin its images."""
    for directory in path.parents:
        found = directory / "kustomization.yaml"
        if found.exists():
            return yaml.safe_load(found.read_text()) or {}
        if directory == ROOT:
            break
    return {}


def as_deployed(image: str, overrides: list[dict[str, str]]) -> str:
    """The image after the kustomization's `images:` pins, as cert-manager's are pinned."""
    name = image.split("@")[0].rsplit(":", 1)[0] if "/" in image else image.split(":")[0]
    for override in overrides:
        if override["name"] == name and "digest" in override:
            return f"{image.split('@')[0]}@{override['digest']}"
    return image


def pod_specs(node: Any) -> Iterator[dict[str, Any]]:
    if isinstance(node, dict):
        if "containers" in node and isinstance(node["containers"], list):
            yield node
        for value in node.values():
            yield from pod_specs(value)
    elif isinstance(node, list):
        for value in node:
            yield from pod_specs(value)


def images() -> list[tuple[Path, str | None, str]]:
    """(file, namespace, image) for every container in every manifest."""
    found = []
    for path in manifest_files():
        settings = kustomization(path)
        for document in yaml.safe_load_all(path.read_text()):
            if not isinstance(document, dict):
                continue
            namespace = (document.get("metadata") or {}).get("namespace") or settings.get(
                "namespace"
            )
            for spec in pod_specs(document):
                for container in [*spec.get("initContainers", []), *spec["containers"]]:
                    if "image" in container:  # a patch may change a container but not its image
                        image = as_deployed(container["image"], settings.get("images", []))
                        found.append((path.relative_to(ROOT), namespace, image))
    return found


def built_by_make_images() -> set[str]:
    """The names `make images` builds, by the same rules as the Makefile."""
    names = {
        f"windops-{p.parent.name.removesuffix('-service')}"
        for p in ROOT.glob("services/*/Dockerfile")
    }
    names |= {
        f"windops-mcp-{p.parent.name.removesuffix('-mcp')}"
        for p in ROOT.glob("mcp-servers/*/Dockerfile")
    }
    names |= {f"windops-{p.parent.name}" for p in ROOT.glob("infrastructure/docker/*/Dockerfile")}
    return names | {"windops-simulator", "windops-frontend"}


def normalized(image: str) -> str:
    """The name as the policy controller matches it: docker.io images under index.docker.io, and
    a pinned image by name and digest, without its tag."""
    if "@" in image:
        name, digest = image.split("@")
        image = f"{name.rsplit(':', 1)[0] if ':' in name.split('/')[-1] else name}@{digest}"
    host, _, rest = image.partition("/")
    if not rest or ("." not in host and ":" not in host and host != "localhost"):
        # No registry named: Docker Hub, with official images under library/.
        host, rest = "index.docker.io", image if rest else f"library/{image}"
    if host == "docker.io":
        host = "index.docker.io"
    return f"{host}/{rest}"


def policies() -> dict[str, dict[str, Any]]:
    return {d["metadata"]["name"]: d for d in render(POLICY_CONTROLLER / "policies")}


# ------------------------------------------------------------------------------- what runs


def test_the_manifests_were_found() -> None:
    assert len(images()) > 40


@pytest.mark.parametrize("found", images(), ids=lambda item: f"{item[0]}:{item[2]}")
def test_every_image_is_ours_from_the_registry_or_pinned_by_digest(
    found: tuple[Path, str | None, str],
) -> None:
    path, _, image = found
    assert OURS.match(image) or DIGEST.search(image), (
        f"{path}: {image} must be {REGISTRY}/windops-<name>:local, signed by make images, "
        "or a third-party image pinned by digest"
    )


def test_every_image_of_ours_is_built_and_signed_by_make_images() -> None:
    ours = {match.group(1) for _, _, image in images() if (match := OURS.match(image))}
    assert ours <= built_by_make_images(), ours - built_by_make_images()


def test_the_service_template_uses_the_registry() -> None:
    for template in ROOT.glob("scripts/dev/service*_template/deploy/*.tmpl"):
        for line in template.read_text().splitlines():
            if line.strip().startswith("image:"):
                assert line.strip() == f"image: {REGISTRY}/{{{{workload}}}}:local", template


@pytest.mark.parametrize("dockerfile", sorted(ROOT.glob("**/Dockerfile")), ids=str)
def test_every_base_image_is_pinned_by_digest(dockerfile: Path) -> None:
    if "node_modules" in dockerfile.parts:
        pytest.skip("not ours")
    stages: set[str] = set()
    for line in dockerfile.read_text().splitlines():
        words = line.split()
        if not words or words[0].upper() != "FROM":
            continue
        base = next(word for word in words[1:] if not word.startswith("--"))
        assert base in stages or DIGEST.search(base), f"{dockerfile}: {base} is not pinned"
        if len(words) >= 4 and words[-2].upper() == "AS":
            stages.add(words[-1])


# ------------------------------------------------------------------------------ admission


def test_only_the_namespaces_of_ours_opt_in_to_signature_checks() -> None:
    namespaces = render(ROOT / "infrastructure" / "kubernetes" / "base" / "namespaces")
    included = {
        n["metadata"]["name"]
        for n in namespaces
        if n["metadata"]["labels"].get("policy.sigstore.dev/include") == "true"
    }
    assert included == set(SIGNED_NAMESPACES)


def test_our_images_need_the_local_key() -> None:
    spec = policies()["windops-signed"]["spec"]
    assert spec["images"] == [{"glob": f"{REGISTRY}/**"}]
    (authority,) = spec["authorities"]
    assert authority["key"]["secretRef"]["name"] == IMAGE_SIGNING_SECRET
    assert "static" not in authority


def test_only_the_pinned_third_party_images_in_signed_namespaces_pass_unsigned() -> None:
    globs = [item["glob"] for item in policies()["windops-pinned-third-party"]["spec"]["images"]]
    third_party = {
        image
        for _, namespace, image in images()
        if namespace in SIGNED_NAMESPACES and not OURS.match(image)
    }
    assert third_party, "windops-system runs the gateway and etcd"
    for image in third_party:
        assert DIGEST.search(image), image
        assert any(fnmatch.fnmatch(normalized(image), glob) for glob in globs), image
    for glob in globs:
        assert any(fnmatch.fnmatch(normalized(image), glob) for image in third_party), (
            f"{glob} lets through an image nothing here runs"
        )


def test_an_image_no_policy_matches_is_refused() -> None:
    config = next(
        d
        for d in render(POLICY_CONTROLLER)
        if d["kind"] == "ConfigMap" and d["metadata"]["name"] == "config-policy-controller"
    )
    assert config["data"]["no-match-policy"] == "deny"


def test_the_webhooks_fail_closed() -> None:
    hooks = [
        hook
        for d in render(POLICY_CONTROLLER)
        if d["kind"].endswith("WebhookConfiguration")
        for hook in d["webhooks"]
    ]
    assert hooks and all(hook["failurePolicy"] == "Fail" for hook in hooks)


def test_the_policy_controller_is_pinned_and_restricted() -> None:
    documents = render(POLICY_CONTROLLER)
    namespace = next(d for d in documents if d["kind"] == "Namespace")
    assert namespace["metadata"]["labels"]["pod-security.kubernetes.io/enforce"] == "restricted"
    deployment = next(d for d in documents if d["kind"] == "Deployment")
    spec = deployment["spec"]["template"]["spec"]
    assert spec["securityContext"]["runAsNonRoot"] is True
    assert spec["securityContext"]["seccompProfile"]["type"] == "RuntimeDefault"
    assert not spec.get("hostNetwork")
    names = {container["name"] for container in spec["containers"]}
    assert names == {"policy-controller-webhook", "registry-reader"}
    for container in spec["containers"]:
        assert DIGEST.search(container["image"]), container["image"]
        security = container["securityContext"]
        assert security["readOnlyRootFilesystem"] is True
        assert security["allowPrivilegeEscalation"] is False
        assert security["capabilities"]["drop"] == ["ALL"]
        assert "limits" in container["resources"]


def test_the_controller_reads_the_registry_and_never_writes() -> None:
    config = (POLICY_CONTROLLER / "registry-reader.yaml").read_text()
    assert "listen 127.0.0.1:5000;" in config
    assert re.search(r"limit_except GET \{\s*deny all;\s*\}", config)


def test_the_registry_is_pinned_and_keeps_its_images() -> None:
    documents = render(ROOT / "infrastructure" / "security" / "registry")
    deployment = next(d for d in documents if d["kind"] == "Deployment")
    spec = deployment["spec"]["template"]["spec"]
    (container,) = spec["containers"]
    assert DIGEST.search(container["image"])
    assert spec["securityContext"]["runAsNonRoot"] is True
    assert container["securityContext"]["capabilities"]["drop"] == ["ALL"]
    assert spec["volumes"][0]["persistentVolumeClaim"]["claimName"] == "registry"
    assert deployment["spec"]["strategy"]["type"] == "Recreate"


# --------------------------------------------------------------------------------- signing


def test_images_are_signed_with_the_local_key_and_no_public_log() -> None:
    command = sign_command("windops-alarm", "sha256:" + "a" * 64, 5001)
    assert command[:3] == ["cosign", "sign", "--yes"]
    assert f"--key={publish_images.PRIVATE_KEY}" in command
    assert "--tlog-upload=false" in command
    assert "--new-bundle-format=false" in command
    # Signed through the port-forward, under the name pods use.
    assert "--sign-container-identity=localhost:5000/windops-alarm" in command
    assert command[-1] == f"127.0.0.1:5001/windops-alarm@sha256:{'a' * 64}"


def test_the_key_pair_is_never_committed() -> None:
    """Each file matches the ignore rule for local secrets, read from .gitignore so this holds in
    a copy of the repository without git, as the scaffold check runs."""
    rules = (ROOT / ".gitignore").read_text().splitlines()
    assert "infrastructure/**/secrets.local.*" in rules
    for path in (
        publish_images.PRIVATE_KEY,
        publish_images.PUBLIC_KEY,
        publish_images.PASSWORD_FILE,
    ):
        assert path.is_relative_to(ROOT / "infrastructure"), path
        assert path.name.startswith("secrets.local."), path


def test_the_digest_comes_from_our_registry() -> None:
    digests = ["other.io/windops-alarm@sha256:1", "localhost:5000/windops-alarm@sha256:2"]
    assert digest_from(digests, "windops-alarm") == "sha256:2"
    with pytest.raises(publish_images.PublishError):
        digest_from(["localhost:5000/windops-asset@sha256:3"], "windops-alarm")


def workloads(*images: tuple[str, str]) -> dict[str, Any]:
    return {
        "items": [
            {
                "metadata": {"namespace": namespace, "name": f"w{index}"},
                "spec": {"template": {"spec": {"containers": [{"name": "c", "image": image}]}}},
            }
            for index, (namespace, image) in enumerate(images)
        ]
    }


def test_only_workloads_on_an_older_digest_roll_out() -> None:
    new = "sha256:new"
    found = stale_containers(
        workloads(
            ("windops-application", reference("windops-alarm")),
            ("windops-application", "localhost:5000/windops-alarm@sha256:old"),
            ("windops-application", f"localhost:5000/windops-alarm@{new}"),
            ("windops-application", "localhost:5000/windops-alarm-two@sha256:old"),
            ("windops-data", "localhost:5000/windops-alarm@sha256:old"),
            ("windops-application", f"{reference('windops-alarm')}@sha256:old"),
        ),
        "windops-alarm",
        new,
    )
    assert found == [
        ("windops-application", "w0", "c"),
        ("windops-application", "w1", "c"),
        ("windops-application", "w5", "c"),
    ]


# -------------------------------------------------------------------------------- commands


def makefile_target(name: str) -> str:
    text = (ROOT / "Makefile").read_text()
    match = re.search(rf"^{name}:.*?(?=^\S)", text, re.MULTILINE | re.DOTALL)
    assert match, name
    return match.group(0)


def test_make_images_signs_what_it_builds() -> None:
    target = makefile_target("images")
    assert "scripts.setup.publish_images $$built" in target
    assert ' -t "$$name:local"' not in target


def test_make_infra_checks_signatures_before_any_workload_of_ours() -> None:
    target = makefile_target("infra")
    controller = target.index("infrastructure/security/policy-controller\n")
    assert controller < target.index("policy-controller/policies")
    assert controller < target.index("infrastructure/security/keycloak")
    assert controller < target.index("base/data")


def test_make_cluster_starts_the_registry() -> None:
    assert "infrastructure/security/registry" in makefile_target("cluster")


def test_the_frontend_takes_alpines_fixes_and_still_runs_unprivileged() -> None:
    """Its base is the newest nginx image, yet Alpine's fixes reach the repository first, and the
    release scan refuses a fixable high or critical vulnerability (ADR 0066)."""
    final = (ROOT / "frontend/Dockerfile").read_text().split("\nFROM ")[-1]
    assert final.index("USER root") < final.index("RUN apk upgrade --no-cache")
    assert final.rstrip().splitlines()[-2:] == ["USER 101", "EXPOSE 8080"]
