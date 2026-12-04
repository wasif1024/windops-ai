"""Redis, Qdrant and etcd on AKS: the local manifests, with credentials kept in Key Vault (M15)."""

import json
from pathlib import Path
from typing import Any

import pytest

from scripts.setup import azure_platform, azure_stores
from scripts.setup.azure_deploy import AzureError
from scripts.setup.provision_postgres import ADMIN_KEY
from scripts.setup.redis_access import CACHE_SERVICES

ROOT = Path(__file__).resolve().parent.parent


def test_redis_has_a_password_for_its_administrator_and_each_cache_user() -> None:
    passwords = json.loads(azure_stores.new_redis_passwords())
    assert set(passwords) == {ADMIN_KEY, *CACHE_SERVICES}
    assert len(set(passwords.values())) == len(passwords)
    acl, admin, qdrant = azure_stores.store_secrets(passwords, "qdrant-key")
    users = acl["stringData"]["users.acl"]
    assert users.startswith("user default off")
    assert all(f">{password}" in users for password in passwords.values())
    assert admin["stringData"]["password"] == passwords[ADMIN_KEY]
    assert qdrant["metadata"]["name"] == "windops-qdrant-api-key"
    assert {s["metadata"]["namespace"] for s in (acl, admin, qdrant)} == {"windops-data"}


def test_the_secrets_are_the_ones_the_stores_read() -> None:
    passwords = json.loads(azure_stores.new_redis_passwords())
    made = {s["metadata"]["name"] for s in azure_stores.store_secrets(passwords, "k")}
    manifests = "".join(
        p.read_text() for p in (ROOT / "infrastructure" / "data").glob("*/*.yaml")
    )  # fmt: skip
    for name in ("windops-redis-acl", "windops-redis-admin", "windops-qdrant-api-key"):
        assert name in made and name in manifests, name


def test_stored_passwords_missing_a_newer_service_are_refused() -> None:
    stored = json.dumps({ADMIN_KEY: "a"})
    with pytest.raises(AzureError, match="lacks"):
        azure_stores.redis_passwords(stored)


def test_a_vault_secret_is_made_once_and_read_back_after(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[list[str]] = []
    vault: dict[str, str] = {}

    class Done:
        returncode, stderr = 0, ""

    def run(command: list[str], **options: Any) -> Done:
        calls.append(command)
        vault["name"] = options["input"]
        return Done()

    def az(*arguments: str, capture: bool = True) -> str:
        calls.append(list(arguments))
        return vault["name"] if arguments[:3] == ("keyvault", "secret", "show") else ""

    monkeypatch.setattr("subprocess.run", run)
    monkeypatch.setattr(azure_stores, "az", az)
    monkeypatch.setattr(azure_stores, "az_json", lambda *_: ["name"] if vault else [])
    first = azure_stores.vault_secret("kv", "name", lambda: "made-once")
    second = azure_stores.vault_secret("kv", "name", lambda: pytest.fail("made again"))
    assert first == ("made-once", True) and second == ("made-once", False)
    # The value travels on standard input: never on a command line, never in a file.
    assert not any("made-once" in argument for call in calls for argument in call)
    assert "/dev/stdin" in calls[0]


def test_the_stores_are_the_local_manifests_in_their_namespaces() -> None:
    documents = azure_stores.store_documents(azure_platform.rendered)
    workloads = {(d["kind"], d["metadata"]["name"]): d["metadata"]["namespace"] for d in documents}
    assert workloads[("Deployment", "windops-redis")] == "windops-data"
    assert workloads[("StatefulSet", "windops-qdrant")] == "windops-data"
    assert workloads[("StatefulSet", "windops-etcd")] == "windops-system"
    certificates = [d for d in documents if d["kind"] == "Certificate"]
    assert certificates
    issuers = {d["metadata"]["name"] for d in azure_platform.issuer_documents()
               if d["kind"] == "ClusterIssuer"}  # fmt: skip
    assert all(c["spec"]["issuerRef"]["name"] in issuers for c in certificates)


def test_the_stores_deploy_after_cert_manager_and_before_the_services() -> None:
    source = (ROOT / "scripts" / "setup" / "azure_platform.py").read_text()
    deploy = source[
        source.index("def deploy_platform(") : source.index(
            "# ---", source.index("def deploy_platform(")
        )
    ]
    assert deploy.index("install_cert_manager(") < deploy.index("deploy_stores(")
    assert deploy.index("deploy_stores(") < deploy.index('print("Deploying the services")')
    prove = source[source.index("def prove_platform(") :]
    assert "prove_stores(" in prove


def test_deploy_writes_the_secrets_then_waits_for_each_store(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    applied: list[list[dict[str, Any]]] = []
    commands: list[tuple[str, ...]] = []
    values = {
        azure_stores.REDIS_PASSWORDS: azure_stores.new_redis_passwords(),
        azure_stores.QDRANT_KEY: "qdrant-key",
    }
    monkeypatch.setattr(
        azure_stores, "vault_secret", lambda vault, name, make: (values[name], False)
    )

    def kubectl(*arguments: str) -> str:
        commands.append(arguments)
        return ""

    azure_stores.deploy_stores("kv", kubectl, applied.append, azure_platform.rendered)
    assert [d["kind"] for d in applied[0]] == ["Secret", "Secret", "Secret"]
    waited = [c[2] for c in commands if c[:2] == ("rollout", "status")]
    assert waited == [workload for workload, _ in azure_stores.ROLLOUTS]
