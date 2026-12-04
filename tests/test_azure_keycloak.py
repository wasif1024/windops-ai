"""Keycloak on AKS, signed in to Azure PostgreSQL by its Entra Workload ID (ADR 0059)."""

import json
import re
from pathlib import Path
from typing import Any

import pytest
from windops_migrations.provision import Role

from scripts.setup import azure_keycloak, azure_platform, azure_stores

ROOT = Path(__file__).resolve().parent.parent
OBJECT_ID = "00000000-0000-4000-8000-000000000001"


@pytest.fixture(scope="module")
def documents() -> list[dict[str, Any]]:
    outputs = {"postgresHost": "psql-windops-staging-abc.postgres.database.azure.com"}
    return azure_keycloak.keycloak_documents(
        outputs, "crwindops", "abc123", azure_platform.rendered, "client-id"
    )


def deployment(documents: list[dict[str, Any]]) -> dict[str, Any]:
    return next(d for d in documents if d["kind"] == "Deployment")


def environment(documents: list[dict[str, Any]]) -> dict[str, Any]:
    container = deployment(documents)["spec"]["template"]["spec"]["containers"][0]
    return {item["name"]: item for item in container["env"]}


def test_its_role_passes_the_provisioning_jobs_own_checks() -> None:
    role = Role.parse(azure_keycloak.database_role(OBJECT_ID))
    assert (role.principal, role.database) == ("id-windops-keycloak", "windops_keycloak")


def test_keycloak_is_given_no_database_password(documents: list[dict[str, Any]]) -> None:
    assert not azure_keycloak.passwords_in(deployment(documents))
    env = environment(documents)
    assert env["KC_DB_USERNAME"]["value"] == "id-windops-keycloak"
    assert env["KC_DB_URL_DATABASE"]["value"] == "windops_keycloak"
    # Every database setting is literal: none comes from the local password Secret.
    assert "windops-keycloak-database" not in json.dumps(deployment(documents))


def test_it_signs_in_by_entra_and_checks_the_servers_certificate(
    documents: list[dict[str, Any]],
) -> None:
    properties = environment(documents)["KC_DB_URL_PROPERTIES"]["value"]
    assert f"authenticationPluginClassName={azure_keycloak.PLUGIN}" in properties
    assert "sslmode=verify-full" in properties


def test_it_runs_as_its_federated_service_account(documents: list[dict[str, Any]]) -> None:
    account = next(d for d in documents if d["kind"] == "ServiceAccount")
    assert account["metadata"]["annotations"] == {"azure.workload.identity/client-id": "client-id"}
    template = deployment(documents)["spec"]["template"]
    assert template["metadata"]["labels"]["azure.workload.identity/use"] == "true"
    assert template["spec"]["serviceAccountName"] == account["metadata"]["name"]
    assert (
        template["spec"]["containers"][0]["image"] == "crwindops.azurecr.io/windops-keycloak:abc123"
    )
    # The Bicep federates exactly that account with Keycloak's identity.
    workloads = json.loads(
        (ROOT / "infrastructure/azure/bicep/generated/workloads.json").read_text()
    )
    keycloak = next(w for w in workloads if w["name"] == "windops-keycloak")
    assert keycloak["namespace"] == account["metadata"]["namespace"] == "windops-system"


def test_the_gateway_is_trusted_from_akss_pod_network(documents: list[dict[str, Any]]) -> None:
    compute = (ROOT / "infrastructure/azure/bicep/modules/compute.bicep").read_text()
    pod_cidr = re.search(r"podCidr: '([^']+)'", compute)
    assert pod_cidr and pod_cidr[1] == azure_keycloak.POD_CIDR
    assert environment(documents)["KC_PROXY_TRUSTED_ADDRESSES"]["value"] == azure_keycloak.POD_CIDR


def test_the_local_manifest_is_unchanged() -> None:
    local = (ROOT / "infrastructure/security/keycloak/keycloak.yaml").read_text()
    assert "KC_DB_PASSWORD" in local and "windops-keycloak-database" in local


def test_the_image_carries_the_entra_plugin() -> None:
    dockerfile = (ROOT / "infrastructure/docker/keycloak/Dockerfile").read_text()
    pom = (ROOT / "infrastructure/docker/keycloak/azure/pom.xml").read_text()
    assert "/opt/keycloak/providers/" in dockerfile
    # Copied in before kc.sh build, which indexes providers.
    assert dockerfile.index("/opt/keycloak/providers/") < dockerfile.index("kc.sh build")
    assert "<artifactId>azure-identity-extensions</artifactId>" in pom
    # Keycloak's own Netty, Jackson and driver are kept, not shadowed.
    for excluded in ("io.netty", "com.fasterxml.jackson.core", "org.postgresql"):
        assert f"<groupId>{excluded}</groupId>" in pom


def test_keycloak_deploys_after_its_login_exists_and_before_the_services() -> None:
    source = (ROOT / "scripts/setup/azure_platform.py").read_text()
    start = source.index("def deploy_platform(")
    deploy = source[start : source.index("# ---", start)]
    assert deploy.index("run_migrations.run_job(yaml.safe_dump(job)") < deploy.index(
        "deploy_keycloak("
    )
    assert deploy.index("deploy_keycloak(") < deploy.index('print("Deploying the services")')
    assert "prove_keycloak(" in source[source.index("def prove_platform(") :]


def test_deploy_writes_the_admin_secret_then_waits(monkeypatch: pytest.MonkeyPatch) -> None:
    applied: list[list[dict[str, Any]]] = []
    commands: list[tuple[str, ...]] = []
    monkeypatch.setattr(azure_stores, "vault_secret", lambda *_: ("admin-password", False))

    def kubectl(*arguments: str) -> str:
        commands.append(arguments)
        return ""

    azure_keycloak.deploy_keycloak("kv", [{"kind": "Deployment"}], kubectl, applied.append)
    assert applied[0][0]["metadata"]["name"] == "windops-keycloak-admin"
    assert applied[1] == [{"kind": "Deployment"}]
    assert commands[0][:3] == ("rollout", "status", "deployment/windops-keycloak")


def test_a_wrong_password_is_refused_as_oauth_says() -> None:
    """Keycloak answers 400 invalid_grant, as RFC 6749 says; the first Azure run expected 401."""
    assert azure_keycloak.refused_as_wrong_credentials((400, "invalid_grant"))
    assert not azure_keycloak.refused_as_wrong_credentials((401, "invalid_grant"))
    assert not azure_keycloak.refused_as_wrong_credentials((400, "invalid_request"))
    assert not azure_keycloak.refused_as_wrong_credentials((200, ""))
