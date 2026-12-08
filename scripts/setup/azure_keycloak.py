"""Keycloak on AKS, signed in to Azure PostgreSQL by its Entra Workload ID (M15 step 2, ADR 0059).

Locally Keycloak signs in to PostgreSQL with a password. On Azure the server takes only Entra
sign-in, so Keycloak uses its own managed identity, as every service does:

- Its image carries Microsoft's JDBC plugin, `AzurePostgresqlAuthenticationPlugin`, which asks
  Entra for a short-lived token whenever the driver opens a connection.
- Its pod runs as the `windops-keycloak` service account, which Workload ID federates with
  `id-windops-keycloak`. The provisioning Job makes that identity the login for its database.
- The driver checks the server's certificate and name against the JDK's public roots.

The manifests are the ones `make infra` applies locally, changed only where Azure differs: the
image, the identity, the database settings without a password, and the pod network the gateway
forwards from. Its admin password is kept in Key Vault, made once.
"""

import copy
import secrets
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

from scripts.setup import azure_stores
from scripts.setup.azure_deploy import az

REPOSITORY = Path(__file__).resolve().parents[2]
MANIFESTS = REPOSITORY / "infrastructure" / "security" / "keycloak"
IMAGE_CONTEXT = REPOSITORY / "infrastructure" / "docker" / "keycloak"
# What the release scan accepts in Keycloak's image alone, each with its reason and expiry.
EXCEPTIONS = IMAGE_CONTEXT / "keycloak.trivyignore.yaml"
NAME = "windops-keycloak"
NAMESPACE = "windops-system"
# Its own database on the Azure server. Locally it is "keycloak"; the provisioning Job takes only
# names that start windops_, so the Azure one does.
DATABASE = "windops_keycloak"
LOGIN = f"id-{NAME}"
# A name in Key Vault, not a secret.
ADMIN_PASSWORD = "windops-keycloak-admin-password"  # noqa: S105
# AKS's pod network (modules/compute.bicep in the Azure Bicep): the gateway forwards from it.
POD_CIDR = "192.168.0.0/16"
PLUGIN = "com.azure.identity.extensions.jdbc.postgresql.AzurePostgresqlAuthenticationPlugin"
# Verified against the JDK's public roots, which Azure's certificate chains to (GRP-005).
DATABASE_PROPERTIES = (
    "?sslmode=verify-full&sslfactory=org.postgresql.ssl.DefaultJavaSSLFactory"
    f"&authenticationPluginClassName={PLUGIN}"
)
# The local password-based settings, replaced on Azure.
DATABASE_SECRET = "windops-keycloak-database"  # noqa: S105


def database_role(principal_id: str) -> str:
    """The provisioning Job's --role: the login, its Entra object, and its database."""
    return f"{LOGIN}={principal_id}={DATABASE}"


def image(registry: str, tag: str) -> str:
    return f"{registry}.azurecr.io/{NAME}:{tag}"


def push_image(registry: str, tag: str, vault: str) -> None:
    """Build Keycloak's image, with the plugin, for the nodes' platform, then scan, push and
    sign it, as every image of ours (azure_signing)."""
    from scripts.setup import azure_signing

    reference = image(registry, tag)
    print(f"Building {reference}")
    subprocess.run(
        ["docker", "build", "--quiet", "--platform", "linux/amd64", "--tag", reference,
         str(IMAGE_CONTEXT)], check=True, stdout=subprocess.DEVNULL,
    )  # fmt: skip
    azure_signing.publish(reference, vault, EXCEPTIONS)
    # The registry has it now, and the agent's disk is small (azure_platform.build_and_push).
    subprocess.run(["docker", "image", "rm", reference], check=False, stdout=subprocess.DEVNULL)


def _value(name: str, value: str) -> dict[str, str]:
    return {"name": name, "value": value}


def azure_environment(
    env: list[dict[str, Any]], postgres_host: str
) -> list[dict[str, Any]]:  # fmt: skip
    """Keycloak's variables on Azure: the database by Entra, with no password anywhere."""
    database = {
        "KC_DB_URL_HOST": postgres_host,
        "KC_DB_URL_PORT": "5432",
        "KC_DB_URL_DATABASE": DATABASE,
        "KC_DB_USERNAME": LOGIN,
        "KC_DB_URL_PROPERTIES": DATABASE_PROPERTIES,
        "KC_PROXY_TRUSTED_ADDRESSES": POD_CIDR,
    }
    out = []
    for item in env:
        name = item["name"]
        if name == "KC_DB_PASSWORD":
            continue
        out.append(_value(name, database[name]) if name in database else item)
    missing = set(database) - {item["name"] for item in out}
    if missing:
        raise ValueError(f"Keycloak's manifest no longer sets {sorted(missing)}")
    return out


def keycloak_documents(
    outputs: dict[str, Any],
    registry: str,
    tag: str,
    rendered: Callable[[Path], list[dict[str, Any]]],
    client_id: str,
) -> list[dict[str, Any]]:
    """The local manifests, changed only where Azure differs, and Keycloak's service account."""
    documents = []
    for original in rendered(MANIFESTS):
        document = copy.deepcopy(original)
        document["metadata"].setdefault("namespace", NAMESPACE)
        if document["kind"] == "Deployment":
            template = document["spec"]["template"]
            template["metadata"]["labels"]["azure.workload.identity/use"] = "true"
            spec = template["spec"]
            spec["serviceAccountName"] = NAME
            for container in spec["containers"]:
                container["image"] = image(registry, tag)
                container["imagePullPolicy"] = "IfNotPresent"
                container["env"] = azure_environment(container["env"], outputs["postgresHost"])
        documents.append(document)
    account = {
        "apiVersion": "v1",
        "kind": "ServiceAccount",
        "metadata": {
            "name": NAME,
            "namespace": NAMESPACE,
            "labels": {"app.kubernetes.io/name": NAME, "app.kubernetes.io/part-of": "windops"},
            "annotations": {"azure.workload.identity/client-id": client_id},
        },
    }
    return [account, *documents]


def admin_secret(password: str) -> dict[str, Any]:
    return azure_stores.secret("windops-keycloak-admin", NAMESPACE, {"password": password})


def deploy_keycloak(
    vault: str,
    documents: list[dict[str, Any]],
    kubectl: Callable[..., str],
    apply: Callable[[list[dict[str, Any]]], None],
) -> None:
    password, made = azure_stores.vault_secret(
        vault, ADMIN_PASSWORD, lambda: secrets.token_urlsafe(32)
    )
    print("Made Keycloak's admin login, kept in Key Vault" if made
          else "Using Keycloak's admin login in Key Vault")  # fmt: skip
    apply([admin_secret(password)])
    apply(documents)
    # The first start creates Keycloak's tables in its new database.
    kubectl("rollout", "status", f"deployment/{NAME}", f"--namespace={NAMESPACE}",
            "--timeout=900s")  # fmt: skip
    print("Deployed Keycloak, signed in to PostgreSQL by Entra")


# --- the proof


def admin_token_answer(ca_pem: str, password: str, port: int) -> tuple[int, str]:
    """Keycloak's answer to its administrator signing in, through a port-forward: the status,
    and the OAuth error if any."""
    import ssl

    import httpx

    context = ssl.create_default_context(cadata=ca_pem)
    with httpx.Client(verify=context, timeout=15) as client:
        answer = client.post(
            f"https://localhost:{port}/auth/realms/master/protocol/openid-connect/token",
            data={"grant_type": "password", "client_id": "admin-cli",
                  "username": "windops_admin", "password": password},
        )  # fmt: skip
    error = answer.json().get("error", "") if answer.status_code != 200 else ""
    return answer.status_code, error


def refused_as_wrong_credentials(answer: tuple[int, str]) -> bool:
    """A wrong password is refused as OAuth 2 says (RFC 6749, 5.2): 400 with invalid_grant."""
    return answer == (400, "invalid_grant")


def passwords_in(deployment: dict[str, Any]) -> list[str]:
    """Any database password Keycloak's pod is given, by variable or by Secret."""
    found = []
    for container in deployment["spec"]["template"]["spec"]["containers"]:
        for item in container.get("env") or []:
            reference = (item.get("valueFrom") or {}).get("secretKeyRef") or {}
            if item["name"] == "KC_DB_PASSWORD" or reference.get("name") == DATABASE_SECRET:
                found.append(item["name"])
    return found


def prove_keycloak(
    vault: str, context: str, kubectl: Callable[..., str], check: Callable[[bool, str], None],
    port: int, ca_pem: str,
) -> None:  # fmt: skip
    import json
    import time

    import httpx

    deployment = json.loads(kubectl("get", f"deployment/{NAME}", f"--namespace={NAMESPACE}",
                                    "--output=json"))  # fmt: skip
    check(not passwords_in(deployment), "Keycloak is given no database password")
    kubectl("rollout", "status", f"deployment/{NAME}", f"--namespace={NAMESPACE}",
            "--timeout=120s")  # fmt: skip
    check(True, "Keycloak is ready: it signed in to PostgreSQL by Entra and made its tables")
    password = az("keyvault", "secret", "show", "--vault-name", vault, "--name", ADMIN_PASSWORD,
                  "--query", "value", "--output", "tsv")  # fmt: skip
    forward = subprocess.Popen(
        ["kubectl", "--context", context, "port-forward", f"--namespace={NAMESPACE}",
         f"service/{NAME}", f"{port}:8443"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )  # fmt: skip
    try:
        status = 0
        for _ in range(30):
            try:
                status, _ = admin_token_answer(ca_pem, password, port)
                break
            except httpx.HTTPError:
                time.sleep(2)
        check(status == 200, "Keycloak's administrator signs in, over TLS from the internal CA")
        wrong = admin_token_answer(ca_pem, "not-the-password", port)
        check(refused_as_wrong_credentials(wrong), f"and a wrong password is refused: {wrong}")
    finally:
        forward.terminate()
