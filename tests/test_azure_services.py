"""The rest of the services on AKS: Redis logins, mounted Secrets and the realm (M15 step 3)."""

import json
import os
from typing import Any

import pytest

from scripts.setup import azure_platform, azure_realm, azure_services, azure_stores, identity_seed
from scripts.setup.azure_deploy import AzureError
from scripts.setup.local_secrets import PROVIDER_KEYS


def passwords() -> dict[str, str]:
    return dict(json.loads(azure_stores.new_redis_passwords()))


def test_each_caching_service_reads_a_login_made_from_key_vaults_passwords() -> None:
    made = azure_services.cache_values(passwords())
    services = [
        d for d in azure_platform.rendered(azure_platform.OVERLAY) if azure_platform.chosen(d)
    ]
    needed = {n for n in azure_platform.needed_secrets(services) if "-cache--" in n}
    assert needed and needed <= set(made)
    assert made["windops-telemetry-cache--host"] == "windops-redis.windops-data.svc.cluster.local"
    assert made["windops-telemetry-cache--username"] == "windops_telemetry"


def test_mounted_secrets_hold_only_the_provider_keys_that_exist() -> None:
    made = azure_services.mounted_secrets(
        "pem", "qdrant", {"windops-anthropic-api-key": "sk-test", "windops-tavily-api-key": " "}
    )
    names = {(s["metadata"]["name"], s["metadata"]["namespace"]) for s in made}
    assert ("windops-agent-token-key", "windops-system") in names
    assert ("windops-qdrant-api-key", "windops-application") in names
    assert ("windops-anthropic-api-key", "windops-application") in names
    # A blank key is no key: that feature waits, as locally.
    assert not any(n == "windops-tavily-api-key" for n, _ in names)
    assert {n for _, n, _ in PROVIDER_KEYS} >= {n for n, _ in names if "api-key" in n} - {
        "windops-qdrant-api-key"
    }


def test_the_agent_token_key_is_an_ecdsa_p256_private_key() -> None:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    key = serialization.load_pem_private_key(azure_services.new_agent_token_key().encode(), None)
    assert isinstance(key, ec.EllipticCurvePrivateKey) and key.curve.name == "secp256r1"


def test_the_realm_is_seeded_in_a_process_that_names_azure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, Any] = {}

    class Done:
        returncode = 0

    def run(command: list[str], **options: Any) -> Done:
        seen["command"], seen["env"] = command, options["env"]
        return Done()

    monkeypatch.setattr("subprocess.run", run)
    azure_services.seed_realm("kv", "aks-context", "https://windops.example")
    assert seen["command"][-2:] == ["scripts.setup.azure_realm", "kv"]
    assert seen["env"]["WINDOPS_KUBE_CONTEXT"] == "aks-context"
    assert seen["env"]["WINDOPS_PUBLIC_URL"] == "https://windops.example"
    assert seen["env"]["WINDOPS_ALLOWED_ORIGINS"] == "https://windops.example"


def test_the_identity_services_client_is_kept_as_its_provider_class_reads_it() -> None:
    values = azure_realm.identity_client_values("secret", "exchange-secret")
    assert set(values) == azure_services.SEEDED
    assert values["windops-identity-keycloak--client-secret"] == "secret"


def test_the_clients_secrets_reach_key_vault_after_the_internal_ca_is_dropped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Seeding trusts only the internal CA; az must trust Azure's public one again."""
    written: list[tuple[str, str | None]] = []
    monkeypatch.setattr(azure_realm, "az", lambda *_: "admin-password")
    monkeypatch.setattr(azure_realm, "vault_secret", lambda vault, name, make: ("{}", False))
    monkeypatch.setattr(
        azure_realm, "set_vault_secret",
        lambda vault, name, value: written.append((name, os.environ.get("SSL_CERT_FILE"))),
    )  # fmt: skip
    monkeypatch.setattr(identity_seed, "wait_for_keycloak", lambda: None)

    class Admin:
        def __enter__(self) -> str:
            os.environ["SSL_CERT_FILE"] = "/tmp/internal-ca.crt"  # noqa: S108
            return "https://127.0.0.1:1/auth"

        def __exit__(self, *_: object) -> None:
            return None

    monkeypatch.setattr(identity_seed, "keycloak_admin", Admin)
    monkeypatch.setattr(
        identity_seed, "seed",
        lambda base, admin, demo, stored, store: store("secret", "exchange"),
    )  # fmt: skip
    monkeypatch.delenv("SSL_CERT_FILE", raising=False)
    assert azure_realm.main(["kv"]) == 0
    client = [(name, ca) for name, ca in written if name in azure_services.SEEDED]
    assert len(client) == len(azure_services.SEEDED)
    assert all(ca is None for _, ca in client)


def test_migrations_run_after_the_seed_writes_the_identity_services_secrets() -> None:
    """A migration Job mounts its service's whole SecretProviderClass; a missing name fails it."""
    source = (azure_services.REPOSITORY / "scripts/setup/azure_platform.py").read_text()
    start = source.index("def deploy_platform(")
    deploy = source[start : source.index("# ---", start)]
    migrations = deploy.index("for workload in DATABASE_WORKLOADS:")
    assert deploy.index("seed_realm(") < migrations < deploy.index("apply(context, services)")
    assert deploy.index("run_migrations.run_job(yaml.safe_dump(job)") < deploy.index(
        "deploy_keycloak("
    )


def test_only_the_provider_keys_named_go_to_key_vault_through_stdin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stored: dict[str, str] = {}
    monkeypatch.setattr(azure_stores, "set_vault_secret",
                        lambda vault, name, value: stored.__setitem__(name, value))  # fmt: skip
    values = {"OPENAI_API_KEY": " sk-openai \n", "TAVILY_API_KEY": "tvly",
              "ANTHROPIC_API_KEY": "sk"}  # fmt: skip
    names = azure_services.upload_provider_keys("kv", values, ["OPENAI_API_KEY", "TAVILY_API_KEY"])
    # By the local Secret's name, which the deploy reads them by; Claude's was not named.
    assert names == ["windops-openai-api-key", "windops-tavily-api-key"]
    assert stored == {"windops-openai-api-key": "sk-openai", "windops-tavily-api-key": "tvly"}


@pytest.mark.parametrize(
    ("chosen", "message"),
    [([], "Name provider keys"), (["AZURE_SUBSCRIPTION_ID"], "Name provider keys"),
     (["LANGSMITH_API_KEY"], "Not set in .env: LANGSMITH_API_KEY")],
)  # fmt: skip
def test_a_key_not_named_known_or_set_is_refused(
    monkeypatch: pytest.MonkeyPatch, chosen: list[str], message: str
) -> None:
    monkeypatch.setattr(azure_stores, "set_vault_secret", lambda *_: pytest.fail("stored"))
    with pytest.raises(AzureError, match=message):
        azure_services.upload_provider_keys("kv", {"LANGSMITH_API_KEY": " "}, chosen)
