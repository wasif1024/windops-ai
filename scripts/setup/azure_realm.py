"""Seed Keycloak's realm on AKS: tenants, roles, clients and demo users, as `make identity-seed`
does locally (M15 step 3).

The deploy runs it as its own process, with the cluster and the public address in its environment
(`WINDOPS_KUBE_CONTEXT`, `WINDOPS_PUBLIC_URL`, `WINDOPS_ALLOWED_ORIGINS`), so every setting the
local seed reads at import resolves for Azure:

    python -m scripts.setup.azure_realm <key vault>

What differs from the local seed is where things are kept, since the cluster is deleted after each
run while Key Vault stays:
- Keycloak's admin password, which the Keycloak step made (ADR 0059);
- the demo users' passwords, made once, so a demo login stays the same from run to run;
- the Identity Service's Keycloak client secrets, which its SecretProviderClass reads.
"""

import json
import os
import sys

from scripts.setup import identity_seed
from scripts.setup.azure_deploy import AzureError, az
from scripts.setup.azure_keycloak import ADMIN_PASSWORD
from scripts.setup.azure_stores import set_vault_secret, vault_secret

# Names in Key Vault, not secrets.
DEMO_PASSWORDS = "windops-demo-passwords"
IDENTITY_CLIENT = identity_seed.IDENTITY_CLIENT_RESOURCE


def identity_client_values(secret: str, exchange_secret: str) -> dict[str, str]:
    """What the Identity Service reads, named as its SecretProviderClass names them."""
    values = {
        "url": identity_seed.KEYCLOAK_URL,
        "client-id": identity_seed.IDENTITY_CLIENT_ID,
        "client-secret": secret,
        "exchange-client-id": identity_seed.EXCHANGE_CLIENT_ID,
        "exchange-client-secret": exchange_secret,
    }
    return {f"{IDENTITY_CLIENT}--{key}": value for key, value in values.items()}


def main(argv: list[str]) -> int:
    (vault,) = argv
    admin_password = az(
        "keyvault", "secret", "show", "--vault-name", vault, "--name", ADMIN_PASSWORD,
        "--query", "value", "--output", "tsv",
    )  # fmt: skip
    stored_text, _ = vault_secret(
        vault, DEMO_PASSWORDS, lambda: json.dumps(identity_seed.missing_demo_passwords({}))
    )
    stored = json.loads(stored_text)
    demo = identity_seed.missing_demo_passwords(stored)
    if demo != stored:
        set_vault_secret(vault, DEMO_PASSWORDS, json.dumps(demo))

    client: dict[str, str] = {}

    def store_client(secret: str, exchange_secret: str) -> None:
        client.update(identity_client_values(secret, exchange_secret))

    identity_seed.wait_for_keycloak()
    with identity_seed.keycloak_admin() as base:
        identity_seed.seed(base, admin_password, demo, stored, store_client)
    # Seeding trusts only the internal CA, through SSL_CERT_FILE; az must trust Azure's public one.
    os.environ.pop("SSL_CERT_FILE", None)
    for name, value in client.items():
        set_vault_secret(vault, name, value)
    print(f"Seeded the {identity_seed.REALM} realm on AKS, its demo logins kept in Key Vault")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except AzureError as error:
        print(f"Could not seed the realm: {error}", file=sys.stderr)
        sys.exit(1)
