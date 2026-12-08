"""Every image of ours on Azure is scanned, signed by the vault's key, and checked (ADR 0066)."""

import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts.setup import azure_platform, azure_signing
from scripts.setup.azure_deploy import AzureError

ROOT = Path(__file__).resolve().parent.parent
PIPELINES = ROOT / "infrastructure/azure/pipelines"
REFERENCE = "acrwindops.azurecr.io/windops-asset:abc123"
DIGEST = "sha256:" + "a" * 64


def test_the_image_is_scanned_then_pushed_then_its_digest_signed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    steps: list[str] = []
    monkeypatch.setattr(azure_signing, "scan", lambda reference, exceptions: steps.append("scan"))

    def push(reference: str) -> str:
        steps.append("push")
        return DIGEST

    monkeypatch.setattr(azure_signing, "push", push)
    monkeypatch.setattr(
        azure_signing, "sign", lambda reference, digest, vault: steps.append(f"sign {digest}")
    )
    assert azure_signing.publish(REFERENCE, "kv") == DIGEST
    assert steps == ["scan", "push", f"sign {DIGEST}"]


def test_a_fixable_high_or_critical_vulnerability_stops_the_image(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    command = azure_signing.scan_command(REFERENCE)
    assert command[:2] == ["trivy", "image"] and command[-1] == REFERENCE
    for flag in ("--severity=HIGH,CRITICAL", "--ignore-unfixed", "--exit-code=1",
                 "--skip-db-update", "--cache-backend=memory"):  # fmt: skip
        assert flag in command, flag
    monkeypatch.setattr(azure_signing, "fetch_database", lambda: None)
    found = subprocess.CompletedProcess(command, 1, "CVE-2099-0001 HIGH", "")
    monkeypatch.setattr(subprocess, "run", lambda *_, **__: found)
    with pytest.raises(AzureError, match="not pushed"):
        azure_signing.scan(REFERENCE)


def test_key_vault_signs_the_digest_and_nothing_goes_to_a_public_log() -> None:
    command = azure_signing.sign_command(REFERENCE, DIGEST, "kv-windops")
    assert "--key=azurekms://kv-windops.vault.azure.net/windops-image-signing" in command
    assert command[-1] == f"acrwindops.azurecr.io/windops-asset@{DIGEST}"
    for flag in ("--tlog-upload=false", "--new-bundle-format=false", "--use-signing-config=false",
                 "--sign-container-identity=acrwindops.azurecr.io/windops-asset"):  # fmt: skip
        assert flag in command, flag
    assert not any(part.endswith(".key") for part in command)


def test_the_digest_is_the_one_the_registry_gave() -> None:
    digests = ["other.io/windops-asset@sha256:b", f"acrwindops.azurecr.io/windops-asset@{DIGEST}"]
    assert azure_signing.pushed_digest(REFERENCE, digests) == DIGEST
    with pytest.raises(AzureError):
        azure_signing.pushed_digest(REFERENCE, digests[:1])


def test_the_signing_key_is_made_once_in_key_vault_and_cannot_leave_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, ...]] = []

    def az(*arguments: str) -> str:
        calls.append(arguments)
        if arguments[2] == "show":
            raise AzureError("not found")
        return ""

    monkeypatch.setattr(azure_signing, "az", az)
    azure_signing.ensure_key("kv")
    created = " ".join(calls[-1])
    assert "key create" in created and "--kty EC --curve P-256" in created
    assert "--exportable false" in created and "--ops sign verify" in created


def test_on_aks_the_controller_reads_the_registry_as_its_own_identity() -> None:
    documents = azure_signing.controller_documents(azure_platform.rendered, "client-id")
    assert not any(d["metadata"]["name"] == azure_signing.SIDECAR for d in documents)
    account = next(d for d in documents if d["kind"] == "ServiceAccount"
                   and d["metadata"]["name"] == azure_signing.ACCOUNT)  # fmt: skip
    assert account["metadata"]["annotations"]["azure.workload.identity/client-id"] == "client-id"
    webhook = next(d for d in documents if d["kind"] == "Deployment"
                   and d["metadata"]["name"] == azure_signing.ACCOUNT)  # fmt: skip
    template = webhook["spec"]["template"]
    assert template["metadata"]["labels"]["azure.workload.identity/use"] == "true"
    assert [c["name"] for c in template["spec"]["containers"]] == [azure_signing.ACCOUNT]
    assert not any(azure_signing.SIDECAR in v["name"] for v in template["spec"].get("volumes", []))
    # Still the restricted profile, as locally.
    assert template["spec"]["securityContext"]["runAsNonRoot"] is True


def test_on_aks_our_images_are_matched_by_the_registry_and_the_rest_by_digest() -> None:
    documents = azure_signing.policy_documents(azure_platform.rendered, "acrwindops")
    globs = [image["glob"] for d in documents for image in d["spec"]["images"]]
    assert "acrwindops.azurecr.io/**" in globs and azure_signing.LOCAL_GLOB not in globs
    others = [glob for glob in globs if not glob.startswith("acrwindops")]
    assert others and all("@sha256:" in glob for glob in others)
    signed = next(d for d in documents if d["metadata"]["name"] == "windops-signed")
    authority = signed["spec"]["authorities"][0]["key"]["secretRef"]["name"]
    assert authority == azure_signing.key_secret("PEM")["metadata"]["name"]


def test_the_proof_asks_the_api_server_without_starting_anything(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked: list[tuple[str, ...]] = []
    results: list[tuple[bool, str]] = []

    def kubectl(*arguments: str) -> str:
        asked.append(arguments)
        image = next(a for a in arguments if a.startswith("--image="))
        if azure_signing.UNSIGNED in image:
            raise AzureError(
                'admission webhook "policy.sigstore.dev" denied the request: no matching policies'
            )
        return "pod/windops-signing-probe"

    azure_signing.prove("acrwindops", REFERENCE, kubectl, lambda ok, m: results.append((ok, m)))
    assert all("--dry-run=server" in arguments for arguments in asked)
    assert len(results) == 6 and all(ok for ok, _ in results)


def test_the_platform_installs_the_controller_before_any_workload_of_ours() -> None:
    source = (ROOT / "scripts/setup/azure_platform.py").read_text()
    deploy = source[source.index("def deploy_platform") :]
    controller = deploy.index("azure_signing.install(")
    assert deploy.index("push_images(") < controller
    assert deploy.index("apply(context, rendered(NETWORK))") < controller
    for later in ("install_cert_manager(", "deploy_stores(", "deploy_keycloak(", "run_job("):
        assert controller < deploy.index(later), later


def bicep(name: str) -> str:
    return (ROOT / f"infrastructure/azure/bicep/modules/{name}").read_text()


def test_the_controller_may_only_pull_and_the_admins_may_sign() -> None:
    data = bicep("data.bicep")
    grant = data[data.index("resource imagePolicyPull") :]
    grant = grant[: grant.index("\n}\n")]
    assert "scope: registry" in grant and "roles.registryReader" in grant
    assert "{ admin: admin, role: roles.vaultCryptoOfficer }" in data
    access = bicep("access.bicep")
    assert "namespace: 'cosign-system', account: 'policy-controller-webhook'" in access
    assert "parent: imagePolicyIdentity" in access


def test_the_platform_stage_installs_its_tools_checked_by_checksum() -> None:
    pipeline = yaml.safe_load((PIPELINES / "azure-pipelines.yml").read_text())
    variables = {v["name"]: v.get("value") for v in pipeline["variables"] if "name" in v}
    for name in ("COSIGN_SHA256", "TRIVY_SHA256"):
        assert len(variables[name]) == 64, name
    tools = (PIPELINES / "templates/signing-tools.yml").read_text()
    assert tools.count("sha256sum --check --strict") == 2
    text = (PIPELINES / "azure-pipelines.yml").read_text()
    platform = text[text.index("- stage: Platform") : text.index("- stage: Demo")]
    assert platform.index("signing-tools.yml") < platform.index("azure_deploy platform")


def test_nothing_to_sign_is_left_on_the_agent(monkeypatch: pytest.MonkeyPatch) -> None:
    """The signing env names the CLI's sign-in, never a secret."""
    seen: dict[str, Any] = {}

    def run(command: list[str], **options: Any) -> subprocess.CompletedProcess[str]:
        seen.update(options["env"])
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(subprocess, "run", run)
    azure_signing.sign(REFERENCE, DIGEST, "kv")
    assert seen["AZURE_AUTH_METHOD"] == "cli" and "COSIGN_PASSWORD" not in seen


def test_keycloaks_one_exception_is_its_own_explained_and_expiring(tmp_path: Path) -> None:
    import datetime

    from scripts.setup import azure_keycloak

    exceptions = azure_keycloak.EXCEPTIONS
    entries = yaml.safe_load(exceptions.read_text())["vulnerabilities"]
    assert [e["id"] for e in entries] == ["CVE-2026-102554"]
    assert entries[0]["purls"] == ["pkg:maven/com.google.guava/guava@33.6.0-jre"]
    assert azure_signing.lapsed(exceptions, datetime.date(2027, 1, 30)) == []
    assert azure_signing.lapsed(exceptions, datetime.date(2027, 1, 31))
    assert "--ignorefile=" + str(exceptions) in azure_signing.scan_command(REFERENCE, exceptions)
    assert not any("ignorefile" in part for part in azure_signing.scan_command(REFERENCE))
    unexplained = tmp_path / "x.yaml"
    unexplained.write_text("vulnerabilities:\n  - id: CVE-1\n    expired_at: 2099-01-01\n")
    assert azure_signing.lapsed(unexplained) == [
        "CVE-1 (it needs a statement and an expired_at date)"
    ]


def test_an_expired_exception_stops_the_image_before_it_is_scanned(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    expired = tmp_path / "expired.yaml"
    expired.write_text(
        "vulnerabilities:\n  - id: CVE-1\n    statement: why\n    expired_at: 2020-01-01\n"
    )
    monkeypatch.setattr(azure_signing, "fetch_database", lambda: pytest.fail("scanned"))
    with pytest.raises(AzureError, match="CVE-1 \\(expired 2020-01-01\\)"):
        azure_signing.scan(REFERENCE, expired)
