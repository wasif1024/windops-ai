#!/usr/bin/env python3
"""Create the local cluster's secrets from git-ignored files.

Each file is generated once, with a random value, and then reused so tokens stay valid. Each
secret goes only to the namespaces that need it.
"""

import json
import secrets
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from scripts.lib import settings
from scripts.lib.settings import KUBE_CONTEXT
from scripts.setup.nats_access import ADMIN_USER as NATS_ADMIN_USER
from scripts.setup.nats_access import EVENT_SERVICES, configuration
from scripts.setup.nats_access import SECRETS_FILE as NATS_SECRETS_FILE
from scripts.setup.nats_access import URL as NATS_URL
from scripts.setup.provision_postgres import (
    ADMIN_KEY,
    ADMIN_USER,
    HOST,
    PLATFORM_DATABASES,
    PORT,
    SECRETS_FILE,
    SERVICE_NAMESPACES,
    database_name,
    read_passwords,
)
from scripts.setup.publish_images import PUBLIC_KEY as IMAGE_SIGNING_PUBLIC_KEY
from scripts.setup.publish_images import ensure_signing_key
from scripts.setup.redis_access import ADMIN_USER as REDIS_ADMIN_USER
from scripts.setup.redis_access import CACHE_SERVICES, acl_file
from scripts.setup.redis_access import HOST as REDIS_HOST
from scripts.setup.redis_access import PORT as REDIS_PORT
from scripts.setup.redis_access import SECRETS_FILE as REDIS_SECRETS_FILE

CONTEXT = KUBE_CONTEXT
REPOSITORY = Path(__file__).resolve().parents[2]
LOCAL_DIRECTORY = REPOSITORY / "infrastructure" / "minikube"
NAMESPACES_MANIFEST = REPOSITORY / "infrastructure" / "kubernetes" / "base" / "namespaces"


@dataclass(frozen=True)
class LocalSecret:
    name: str
    key: str
    file_name: str
    namespaces: tuple[str, ...]


LOCAL_SECRETS = (
    LocalSecret(
        name="windops-internal-identity",
        key="signing-key",
        file_name="secrets.local.env",
        namespaces=("windops-system", "windops-application", "windops-mcp"),
    ),
    LocalSecret(
        name="windops-gateway-admin",
        key="admin-key",
        file_name="secrets.local.gateway.env",
        namespaces=("windops-system",),
    ),
    LocalSecret(
        name="windops-qdrant-api-key",
        key="api-key",
        file_name="secrets.local.qdrant.env",
        # Knowledge is its only client, and runs in the application namespace (SRS 11.2).
        namespaces=("windops-data", "windops-application"),
    ),
    LocalSecret(
        name="windops-keycloak-admin",
        key="password",
        file_name="secrets.local.keycloak.env",
        namespaces=("windops-system",),
    ),
    LocalSecret(
        name="windops-grafana-admin",
        key="admin-password",
        file_name="secrets.local.grafana.env",
        namespaces=("windops-observability",),
    ),
)


# The key agent tokens are signed with (ADR 0019). Only the Identity Service's pod mounts it; the
# MCP servers fetch its public half from the Identity Service, over mutual TLS.
AGENT_TOKEN_KEY = LOCAL_DIRECTORY / "secrets.local.agent-token-key.pem"
AGENT_TOKEN_SECRET = "windops-agent-token-key"  # noqa: S105  # A Secret's name, not a key.


def ensure_agent_token_key(path: Path = AGENT_TOKEN_KEY) -> bool:
    """Create an ECDSA P-256 private key, readable only by its owner. Return whether it was."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    if path.exists():
        return False
    pem = ec.generate_private_key(ec.SECP256R1()).private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    path.touch(mode=0o600)
    path.write_bytes(pem)
    return True


def apply_agent_token_key() -> None:
    created = ensure_agent_token_key()
    print(f"{'Created' if created else 'Using'} {AGENT_TOKEN_KEY.name}")
    apply_manifests(
        [
            secret_manifest(
                AGENT_TOKEN_SECRET, "windops-system",
                {"private-key.pem": AGENT_TOKEN_KEY.read_text()},
            )
        ]
    )  # fmt: skip
    print("Applied the agent token key to windops-system")


SIGNING_NAMESPACE_MANIFEST = (
    REPOSITORY / "infrastructure" / "security" / "policy-controller" / "namespace.yaml"
)
IMAGE_SIGNING_SECRET = "windops-image-signing"  # noqa: S105  # A Secret's name, not a key.


def apply_image_signing_key() -> None:
    """The public half of the key `make images` signs with, for the policy controller (ADR 0054)."""
    created = ensure_signing_key()
    print(f"{'Created' if created else 'Using'} {IMAGE_SIGNING_PUBLIC_KEY.name}")
    subprocess.run(
        ["kubectl", "--context", CONTEXT, "apply", f"--filename={SIGNING_NAMESPACE_MANIFEST}"],
        capture_output=True, text=True, check=True,
    )  # fmt: skip
    apply_manifests(
        [
            secret_manifest(
                IMAGE_SIGNING_SECRET, "cosign-system",
                {"cosign.pub": IMAGE_SIGNING_PUBLIC_KEY.read_text()},
            )
        ]
    )  # fmt: skip
    print("Applied the image signing public key to cosign-system")


def ensure_secrets_file(path: Path, key: str) -> bool:
    """Create the file if needed, readable only by its owner. Return whether it was created."""
    if path.exists():
        return False
    path.touch(mode=0o600)
    path.write_text(f"{key}={secrets.token_urlsafe(48)}\n")
    return True


def apply_secret(name: str, namespace: str, path: Path) -> None:
    rendered = subprocess.run(
        [
            "kubectl", "create", "secret", "generic", name,
            f"--namespace={namespace}", f"--from-env-file={path}",
            "--dry-run=client", "--output=yaml",
        ],
        capture_output=True, text=True, check=True,
    ).stdout  # fmt: skip
    subprocess.run(
        ["kubectl", "--context", CONTEXT, "apply", "--filename=-"],
        input=rendered, capture_output=True, text=True, check=True,
    )  # fmt: skip


def ensure_passwords(path: Path, keys: list[str]) -> list[str]:
    """Add a password for each missing key, keeping existing ones. Return the keys added."""
    path.touch(mode=0o600)
    existing = read_passwords(path)
    added = [key for key in keys if key not in existing]
    with path.open("a") as file:
        for key in added:
            file.write(f"{key}={secrets.token_urlsafe(32)}\n")
    return added


def postgres_secrets(passwords: dict[str, str]) -> list[dict[str, object]]:
    """Return the admin Secret and one Secret per service, each only in its own namespace."""
    manifests = [
        secret_manifest(
            "windops-postgres-admin",
            "windops-data",
            {"username": ADMIN_USER, "password": passwords[ADMIN_KEY]},
        )
    ]
    for service, namespace in {**SERVICE_NAMESPACES, **PLATFORM_DATABASES}.items():
        name = database_name(service)
        manifests.append(
            secret_manifest(
                f"windops-{service}-database",
                namespace,
                {
                    "host": HOST,
                    "port": PORT,
                    "database": name,
                    "username": name,
                    "password": passwords[service],
                },
            )
        )
    return manifests


def secret_manifest(name: str, namespace: str, values: dict[str, str]) -> dict[str, object]:
    return {
        "apiVersion": "v1",
        "kind": "Secret",
        "metadata": {"name": name, "namespace": namespace},
        "type": "Opaque",
        "stringData": values,
    }


def apply_postgres_secrets() -> None:
    added = ensure_passwords(SECRETS_FILE, [ADMIN_KEY, *SERVICE_NAMESPACES, *PLATFORM_DATABASES])
    print(f"Added {len(added)} passwords to {SECRETS_FILE.name}")
    apply_manifests(postgres_secrets(read_passwords(SECRETS_FILE)))
    print(f"Applied PostgreSQL credentials for {len(SERVICE_NAMESPACES)} services")


def redis_secrets(passwords: dict[str, str]) -> list[dict[str, object]]:
    """Return the ACL and admin Secrets, and one Secret per service in its own namespace."""
    manifests = [
        secret_manifest("windops-redis-acl", "windops-data", {"users.acl": acl_file(passwords)}),
        secret_manifest(
            "windops-redis-admin",
            "windops-data",
            {"username": REDIS_ADMIN_USER, "password": passwords[ADMIN_KEY]},
        ),
    ]
    for service, namespace in CACHE_SERVICES.items():
        manifests.append(
            secret_manifest(
                f"windops-{service}-cache",
                namespace,
                {
                    "host": REDIS_HOST,
                    "port": REDIS_PORT,
                    "username": database_name(service),
                    "password": passwords[service],
                },
            )
        )
    return manifests


# Provider keys you add to .env, never generated. Each becomes a Secret only where it is used, and
# only once it is set: a module that needs one waits for it (README, "Settings").
PROVIDER_KEYS = (
    # The Knowledge Service's embeddings (M7.2, ADR 0011).
    ("OPENAI_API_KEY", "windops-openai-api-key", ("windops-application",)),
    # The External Intelligence Service's web research, and only its pod mounts it (EXT-005).
    ("TAVILY_API_KEY", "windops-tavily-api-key", ("windops-application",)),
    # Claude, for the Agent Runtime only, whose pod alone mounts it (M8.3).
    ("ANTHROPIC_API_KEY", "windops-anthropic-api-key", ("windops-application",)),
    # LangSmith, for the Agent Runtime's redacted traces only, whose pod alone mounts it (M8.9).
    ("LANGSMITH_API_KEY", "windops-langsmith-api-key", ("windops-application",)),
)


def provider_secrets(values: dict[str, str]) -> list[dict[str, object]]:
    return [
        secret_manifest(name, namespace, {"api-key": values[setting]})
        for setting, name, namespaces in PROVIDER_KEYS
        if values.get(setting, "").strip()
        for namespace in namespaces
    ]


def apply_provider_secrets() -> None:
    manifests = provider_secrets(settings.load())
    apply_manifests(manifests)
    found = {m["metadata"]["name"] for m in manifests}  # type: ignore[index]
    for setting, name, _ in PROVIDER_KEYS:
        print(f"{'Applied' if name in found else 'Skipped, not set:'} {setting}")


def apply_manifests(manifests: list[dict[str, object]]) -> None:
    # Sent over stdin, so no password appears in a process listing.
    for manifest in manifests:
        subprocess.run(
            ["kubectl", "--context", CONTEXT, "apply", "--filename=-"],
            input=json.dumps(manifest), capture_output=True, text=True, check=True,
        )  # fmt: skip


def nats_secrets(passwords: dict[str, str]) -> list[dict[str, object]]:
    """Return the server's configuration, and one Secret per service in its own namespace."""
    manifests = [
        secret_manifest(
            "windops-nats-config", "windops-data", {"nats.conf": configuration(passwords)}
        ),
        secret_manifest(
            "windops-nats-admin",
            "windops-data",
            {"username": NATS_ADMIN_USER, "password": passwords[ADMIN_KEY]},
        ),
    ]
    for service, namespace in EVENT_SERVICES.items():
        manifests.append(
            secret_manifest(
                f"windops-{service}-events",
                namespace,
                {
                    "url": NATS_URL,
                    "username": database_name(service),
                    "password": passwords[service],
                },
            )
        )
    return manifests


def apply_nats_secrets() -> None:
    added = ensure_passwords(NATS_SECRETS_FILE, [ADMIN_KEY, *EVENT_SERVICES])
    print(f"Added {len(added)} passwords to {NATS_SECRETS_FILE.name}")
    apply_manifests(nats_secrets(read_passwords(NATS_SECRETS_FILE)))
    print(f"Applied NATS credentials for {len(EVENT_SERVICES)} services")


def apply_redis_secrets() -> None:
    added = ensure_passwords(REDIS_SECRETS_FILE, [ADMIN_KEY, *CACHE_SERVICES])
    print(f"Added {len(added)} passwords to {REDIS_SECRETS_FILE.name}")
    apply_manifests(redis_secrets(read_passwords(REDIS_SECRETS_FILE)))
    print(f"Applied Redis credentials for {len(CACHE_SERVICES)} services")


def main() -> int:
    try:
        subprocess.run(
            ["kubectl", "--context", CONTEXT, "apply", f"--kustomize={NAMESPACES_MANIFEST}"],
            capture_output=True, text=True, check=True,
        )  # fmt: skip
        for item in LOCAL_SECRETS:
            path = LOCAL_DIRECTORY / item.file_name
            created = ensure_secrets_file(path, item.key)
            print(f"{'Created' if created else 'Using'} {item.file_name}")
            for namespace in item.namespaces:
                apply_secret(item.name, namespace, path)
            print(f"Applied the {item.key} to {', '.join(item.namespaces)}")
        apply_postgres_secrets()
        apply_redis_secrets()
        apply_nats_secrets()
        apply_provider_secrets()
        apply_agent_token_key()
        apply_image_signing_key()
    except subprocess.CalledProcessError as error:
        # Never print the rendered manifest, because it contains the key.
        print(f"Could not apply a secret: {error.stderr}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
