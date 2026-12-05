"""Load the gateway's routes on AKS, as `make gateway-routes` does locally (M15 step 4).

The deploy runs it as its own process, with the cluster and the public address in its environment
(`WINDOPS_KUBE_CONTEXT`, `WINDOPS_PUBLIC_URL`, `WINDOPS_ALLOWED_ORIGINS`), so every setting the
routes name resolves for Azure:

    python -m scripts.setup.azure_routes <key vault>

What differs from the local run is only where the admin key is kept: Key Vault, not a local file.
"""

import sys

from scripts.setup import gateway_routes
from scripts.setup.azure_deploy import AzureError, az
from scripts.setup.azure_gateway import ADMIN_KEY


def main(argv: list[str]) -> int:
    (vault,) = argv
    key = az(
        "keyvault", "secret", "show", "--vault-name", vault, "--name", ADMIN_KEY,
        "--query", "value", "--output", "tsv",
    ).strip()  # fmt: skip
    return gateway_routes.apply_all(key)


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except AzureError as error:
        print(f"Could not load the gateway's routes: {error}", file=sys.stderr)
        sys.exit(1)
