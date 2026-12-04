"""Redis, Qdrant and the gateway's etcd on AKS, as locally (M15, step 1).

They run in the cluster, from the same manifests as on Minikube: the managed alternatives cost more
than a demo needs (docs/azure-plan.md). What changes on Azure is where their credentials come from:

- Key Vault keeps them, so they outlive the cluster, which the pipeline deletes after each run.
  They are made once, the first time, and read back after that.
- The deploy writes the Kubernetes Secrets the stores read from them, as it does for the internal
  CA, so the manifests stay the ones `make infra` applies locally.
- Their certificates come from the `windops-internal` issuer, whose CA is in Key Vault too.

Network policy is not applied here. The local policies allow only the cluster's own endpoints, so
on AKS they would also block Entra, Key Vault, Service Bus and PostgreSQL; Azure's own egress rules
come with the step that deploys every service.
"""

import json
import secrets
import ssl
import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

from scripts.setup.azure_deploy import CA_SECRET, AzureError, az, az_json
from scripts.setup.provision_postgres import ADMIN_KEY
from scripts.setup.redis_access import ADMIN_USER, CACHE_SERVICES, acl_file

REPOSITORY = Path(__file__).resolve().parents[2]
DATA = "windops-data"
SYSTEM = "windops-system"
STORES = (
    (REPOSITORY / "infrastructure" / "data" / "redis", DATA),
    (REPOSITORY / "infrastructure" / "data" / "qdrant", DATA),
    (REPOSITORY / "infrastructure" / "gateway" / "etcd", SYSTEM),
)
# Names in Key Vault, not secrets.
REDIS_PASSWORDS = "windops-redis-passwords"
QDRANT_KEY = "windops-qdrant-api-key"
ROLLOUTS = (
    ("deployment/windops-redis", DATA),
    ("statefulset/windops-qdrant", DATA),
    ("statefulset/windops-etcd", SYSTEM),
)

Kubectl = Callable[..., str]


def vault_secret(vault: str, name: str, make: Callable[[], str]) -> tuple[str, bool]:
    """A Key Vault secret's value, made and stored the first time, and whether it was made now."""
    found = az_json("keyvault", "secret", "list", "--vault-name", vault,
                    "--query", f"[?name=='{name}'].name")  # fmt: skip
    if found:
        value = az("keyvault", "secret", "show", "--vault-name", vault, "--name", name,
                   "--query", "value", "--output", "tsv")  # fmt: skip
        return value, False
    value = make()
    set_vault_secret(vault, name, value)
    return value, True


def set_vault_secret(vault: str, name: str, value: str) -> None:
    """Store a value in Key Vault through standard input: never on a command line, never on disk."""
    result = subprocess.run(
        ["az", "keyvault", "secret", "set", "--vault-name", vault, "--name", name,
         "--file", "/dev/stdin", "--output", "none", "--only-show-errors"],
        input=value, capture_output=True, text=True, check=False,
    )  # fmt: skip
    if result.returncode != 0:
        raise AzureError(f"Key Vault refused a secret: {result.stderr.strip()}")


def new_redis_passwords() -> str:
    """A password for Redis's administrator and for each service that caches, as JSON."""
    logins = [ADMIN_KEY, *CACHE_SERVICES]
    return json.dumps({login: secrets.token_urlsafe(32) for login in logins}, sort_keys=True)


def redis_passwords(stored: str) -> dict[str, str]:
    """The stored passwords, with one made for any service added since they were stored."""
    passwords: dict[str, str] = json.loads(stored)
    missing = [login for login in (ADMIN_KEY, *CACHE_SERVICES) if login not in passwords]
    if missing:
        raise AzureError(
            f"Key Vault's {REDIS_PASSWORDS} lacks {missing}: delete it to make all of them again"
        )
    return passwords


def secret(name: str, namespace: str, values: dict[str, str]) -> dict[str, Any]:
    return {
        "apiVersion": "v1",
        "kind": "Secret",
        "type": "Opaque",
        "metadata": {"name": name, "namespace": namespace,
                     "labels": {"app.kubernetes.io/part-of": "windops"}},
        "stringData": values,
    }  # fmt: skip


def store_secrets(passwords: dict[str, str], qdrant_key: str) -> list[dict[str, Any]]:
    """The Secrets Redis and Qdrant read, as `make secrets` makes them locally."""
    return [
        secret("windops-redis-acl", DATA, {"users.acl": acl_file(passwords)}),
        secret("windops-redis-admin", DATA,
               {"username": ADMIN_USER, "password": passwords[ADMIN_KEY]}),
        secret(QDRANT_KEY, DATA, {"api-key": qdrant_key}),
    ]  # fmt: skip


def store_documents(rendered: Callable[[Path], list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """The stores' manifests, each in the namespace it has locally."""
    documents = []
    for directory, namespace in STORES:
        for document in rendered(directory):
            document["metadata"].setdefault("namespace", namespace)
            documents.append(document)
    return documents


def deploy_stores(
    vault: str,
    kubectl: Kubectl,
    apply: Callable[[list[dict[str, Any]]], None],
    rendered: Callable[[Path], list[dict[str, Any]]],
) -> None:
    stored, made = vault_secret(vault, REDIS_PASSWORDS, new_redis_passwords)
    print("Made Redis's logins, kept in Key Vault" if made else "Using Redis's logins in Key Vault")
    passwords = redis_passwords(stored)
    qdrant_key, made = vault_secret(vault, QDRANT_KEY, lambda: secrets.token_urlsafe(32))
    print(
        "Made Qdrant's API key, kept in Key Vault"
        if made
        else "Using Qdrant's API key in Key Vault"
    )
    apply(store_secrets(passwords, qdrant_key))
    apply(store_documents(rendered))
    for workload, namespace in ROLLOUTS:
        # A new cluster pulls each image, and attaches each disk, for the first time.
        kubectl("rollout", "status", workload, f"--namespace={namespace}", "--timeout=600s")
    print("Deployed Redis, Qdrant and etcd")


# --- the proof


def redis_ping(kubectl: Kubectl, password: str | None) -> str:
    """Redis's answer to PING over TLS, as its administrator, with this password or its own."""
    auth = "" if password is None else f"REDISCLI_AUTH='{password}' "
    command = (f"{auth}redis-cli --tls --cacert /var/run/windops/tls/ca.crt "
               f"--user {ADMIN_USER} --no-auth-warning ping")  # fmt: skip
    try:
        return kubectl("exec", "deployment/windops-redis", f"--namespace={DATA}", "--",
                       "sh", "-c", command).strip()  # fmt: skip
    except AzureError as error:
        return str(error)


def qdrant_status(ca_pem: str, key: str | None, port: int) -> int:
    """Qdrant's answer to a listing, through a port-forward: its certificate names localhost."""
    context = ssl.create_default_context(cadata=ca_pem)
    headers = {} if key is None else {"api-key": key}
    with httpx.Client(verify=context, timeout=10) as client:
        return client.get(f"https://localhost:{port}/collections", headers=headers).status_code


def internal_ca(vault: str) -> str:
    """The internal CA's certificate, without its key, to verify what it issued."""
    pem = az("keyvault", "secret", "show", "--vault-name", vault, "--name", CA_SECRET,
             "--query", "value", "--output", "tsv")  # fmt: skip
    block = next(b for b in pem.split("-----END CERTIFICATE-----") if "BEGIN CERTIFICATE" in b)
    return block[block.index("-----BEGIN CERTIFICATE-----") :] + "-----END CERTIFICATE-----\n"


def prove_stores(
    vault: str, context: str, kubectl: Kubectl, check: Callable[[bool, str], None], port: int
) -> None:
    """Each store answers over TLS, and refuses a caller without its credentials."""
    for workload, namespace in ROLLOUTS:
        kubectl("rollout", "status", workload, f"--namespace={namespace}", "--timeout=120s")
    check(True, "Redis, Qdrant and etcd are ready, each with its certificate from the internal CA")
    check(redis_ping(kubectl, None) == "PONG", "Redis answers over TLS, with its password")
    refused = redis_ping(kubectl, "not-the-password")
    check("PONG" not in refused, "Redis refuses a wrong password")
    # The image has no shell, so etcdctl reports in JSON on its standard output.
    health = json.loads(kubectl("exec", "statefulset/windops-etcd", f"--namespace={SYSTEM}", "--",
                                "etcdctl", "endpoint", "health", "--write-out=json"))  # fmt: skip
    check(all(endpoint["health"] for endpoint in health), "etcd is healthy")
    ca = internal_ca(vault)
    key = az("keyvault", "secret", "show", "--vault-name", vault, "--name", QDRANT_KEY,
             "--query", "value", "--output", "tsv")  # fmt: skip
    forward = subprocess.Popen(
        ["kubectl", "--context", context, "port-forward", f"--namespace={DATA}",
         "statefulset/windops-qdrant",
         f"{port}:6333"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )  # fmt: skip
    try:
        status = 0
        for _ in range(30):
            try:
                status = qdrant_status(ca, key, port)
                break
            except httpx.HTTPError:
                time.sleep(2)
        check(status == 200, "Qdrant answers over TLS, with its API key")
        check(qdrant_status(ca, None, port) in (401, 403), "Qdrant refuses a caller without it")
    finally:
        forward.terminate()
