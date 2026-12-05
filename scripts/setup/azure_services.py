"""What the rest of the services need on AKS beyond their databases (M15 step 3).

The services read most of their settings through SecretProviderClasses, which the azure overlay
makes from their environment (ADR 0006). Three kinds of value have no other source on Azure:

- **Redis logins:** each caching service's host, port, login and password, as `make secrets` makes
  them locally, from the passwords Key Vault keeps (ADR 0058). The SecretProviderClasses read them.
- **Mounted Secrets:** the agent token key, Qdrant's key for the Knowledge Service, and any
  provider key (Claude, OpenAI, Tavily, LangSmith) put in Key Vault under its local name, which
  `make azure-keys` does from `.env`, only for the keys named. The deploy writes these as Secrets.
  Provider keys are optional: without one, that feature waits, and investigations run rehearsed,
  as `WINDOPS_INVESTIGATION_AGENTS` sets.
- **The realm:** Keycloak's tenants, clients and demo users, seeded by `azure_realm` in a process of
  its own, which also keeps the Identity Service's client secrets in Key Vault.
"""

import json
import os
import subprocess
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from scripts.setup import azure_stores
from scripts.setup.azure_deploy import AzureError, az_json
from scripts.setup.local_secrets import PROVIDER_KEYS, redis_secrets

REPOSITORY = Path(__file__).resolve().parents[2]
APPLICATION = "windops-application"
SYSTEM = "windops-system"
# Names in Key Vault and in the cluster, not secrets.
AGENT_TOKEN_KEY = "windops-agent-token-key"  # noqa: S105
SEEDED = frozenset(
    f"windops-identity-keycloak--{key}"
    for key in ("url", "client-id", "client-secret", "exchange-client-id", "exchange-client-secret")
)


def cache_values(passwords: dict[str, str]) -> dict[str, str]:
    """Every caching service's Redis login, named as its SecretProviderClass names them."""
    values = {}
    for manifest in redis_secrets(passwords):
        metadata, data = manifest["metadata"], manifest["stringData"]
        assert isinstance(metadata, dict) and isinstance(data, dict)  # noqa: S101  # Their shape.
        name = str(metadata["name"])
        if name.endswith("-cache"):
            for key, value in data.items():
                values[f"{name}--{key}"] = str(value)
    return values


def write_cache_logins(vault: str, needed: set[str]) -> None:
    """The Redis logins the deployed services read, through standard input."""
    stored, _ = azure_stores.vault_secret(
        vault, azure_stores.REDIS_PASSWORDS, azure_stores.new_redis_passwords
    )
    values = cache_values(azure_stores.redis_passwords(stored))
    for name in sorted(needed & set(values)):
        azure_stores.set_vault_secret(vault, name, values[name])


def new_agent_token_key() -> str:
    """An ECDSA P-256 key, as `make secrets` makes locally (ADR 0019)."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    return (
        ec.generate_private_key(ec.SECP256R1())
        .private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        .decode()
    )


def provider_keys(vault: str) -> dict[str, str]:
    """The provider keys put in Key Vault, by their local Secret's name."""
    names = {name for _, name, _ in PROVIDER_KEYS}
    found = set(az_json("keyvault", "secret", "list", "--vault-name", vault,
                        "--query", "[].name") or [])  # fmt: skip
    keys = {}
    for name in sorted(names & found):
        keys[name], _ = azure_stores.vault_secret(vault, name, lambda: "")
    return keys


def upload_provider_keys(vault: str, values: dict[str, str], chosen: Sequence[str]) -> list[str]:
    """Put the provider keys named, by their .env setting, into Key Vault, through standard input.
    Only those named: which features reach a provider, and at whose cost, is the owner's choice."""
    known = {setting: name for setting, name, _ in PROVIDER_KEYS}
    unknown = sorted(set(chosen) - set(known))
    if unknown or not chosen:
        raise AzureError(f"Name provider keys from: {', '.join(sorted(known))}; not {unknown}")
    empty = sorted(setting for setting in chosen if not values.get(setting, "").strip())
    if empty:
        raise AzureError(f"Not set in .env: {', '.join(empty)}")
    for setting in chosen:
        azure_stores.set_vault_secret(vault, known[setting], values[setting].strip())
    return [known[setting] for setting in chosen]


def mounted_secrets(
    agent_token_key: str, qdrant_key: str, providers: dict[str, str]
) -> list[dict[str, Any]]:
    secrets_ = [
        azure_stores.secret(AGENT_TOKEN_KEY, SYSTEM, {"private-key.pem": agent_token_key}),
        azure_stores.secret(azure_stores.QDRANT_KEY, APPLICATION, {"api-key": qdrant_key}),
    ]
    for _, name, namespaces in PROVIDER_KEYS:
        if providers.get(name, "").strip():
            secrets_ += [azure_stores.secret(name, ns, {"api-key": providers[name]})
                         for ns in namespaces]  # fmt: skip
    return secrets_


def write_mounted_secrets(vault: str, apply: Callable[[list[dict[str, Any]]], None]) -> None:
    token_key, made = azure_stores.vault_secret(vault, AGENT_TOKEN_KEY, new_agent_token_key)
    print("Made the agent token key, kept in Key Vault" if made
          else "Using the agent token key in Key Vault")  # fmt: skip
    qdrant_key, _ = azure_stores.vault_secret(vault, azure_stores.QDRANT_KEY, lambda: "")
    if not qdrant_key:
        raise AzureError("Qdrant's key is missing from Key Vault: the stores step makes it")
    providers = provider_keys(vault)
    named = ", ".join(sorted(providers)) or "none, so those features wait"
    print(f"Provider keys from Key Vault: {named}")
    apply(mounted_secrets(token_key, qdrant_key, providers))


def seed_realm(vault: str, context: str, public_url: str) -> None:
    """Run the realm seed against AKS, in a process whose settings name Azure (azure_realm)."""
    environment = {
        **os.environ,
        "WINDOPS_KUBE_CONTEXT": context,
        "WINDOPS_PUBLIC_URL": public_url,
        "WINDOPS_ALLOWED_ORIGINS": public_url,
    }
    result = subprocess.run(
        [sys.executable, "-m", "scripts.setup.azure_realm", vault],
        cwd=REPOSITORY, env=environment, check=False,
    )  # fmt: skip
    if result.returncode != 0:
        raise AzureError("Seeding Keycloak's realm failed: its output says why")


def realm_issuer(ca_pem: str, port: int) -> str:
    """The issuer the realm announces, through a port-forward to Keycloak."""
    import ssl

    import httpx

    context = ssl.create_default_context(cadata=ca_pem)
    with httpx.Client(verify=context, timeout=15) as client:
        answer = client.get(
            f"https://localhost:{port}/auth/realms/windops/.well-known/openid-configuration"
        )
    answer.raise_for_status()
    return str(json.loads(answer.text)["issuer"])
