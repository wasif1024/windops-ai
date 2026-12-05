"""The way in on AKS: APISIX behind Application Gateway's WAF, and the console (M15 step 4).

App Gateway, which Phase 4A creates, sends every request to `10.40.7.250` over HTTPS, as
`windops-gateway.windops-system.svc`, trusting only the internal CA. This puts APISIX there:
- its Service becomes an internal Azure load balancer at that address, in the nodes' subnet;
- its admin key is made once and kept in Key Vault, where its SecretProviderClass reads it;
- its routes, plugin settings and certificate are loaded into its etcd after every deploy, as
  `make gateway-routes` does locally, by `azure_routes` in a process whose settings name Azure.

Then Prove goes in through the public address, as a browser would, and checks App Gateway finds
APISIX healthy, the console and Keycloak answer through it, the API wants a token, plain HTTP is
redirected, and the WAF refuses an attack.
"""

import base64
import json
import os
import secrets
import ssl
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from scripts.setup import azure_stores
from scripts.setup.azure_deploy import AzureError, az, az_json

REPOSITORY = Path(__file__).resolve().parents[2]
NAME = "windops-gateway"
# The address App Gateway's backend pool names (main.bicep's gatewayInternalIp).
INTERNAL_IP = "10.40.7.250"
# Key Vault's name for the admin key, as the gateway's SecretProviderClass reads it. Not a secret.
ADMIN_KEY = "windops-gateway-admin--admin-key"
# App Gateway's own HTTPS certificate, self-signed by Key Vault for the public address.
PUBLIC_CERTIFICATE = "windops-gateway-tls"
REALM = "windops"
Check = Callable[[bool, str], None]


def internal_load_balancer(document: dict[str, Any]) -> dict[str, Any]:
    """The gateway's Service as an Azure internal load balancer at App Gateway's backend address."""
    if document["kind"] != "Service" or document["metadata"]["name"] != NAME:
        return document
    annotations = document["metadata"].setdefault("annotations", {})
    annotations["service.beta.kubernetes.io/azure-load-balancer-internal"] = "true"
    annotations["service.beta.kubernetes.io/azure-load-balancer-ipv4"] = INTERNAL_IP
    document["spec"]["type"] = "LoadBalancer"
    return document


def ensure_admin_key(vault: str) -> None:
    _, made = azure_stores.vault_secret(vault, ADMIN_KEY, lambda: secrets.token_urlsafe(32))
    print("Made the gateway's admin key, kept in Key Vault" if made
          else "Using the gateway's admin key in Key Vault")  # fmt: skip


def load_routes(vault: str, context: str, public_url: str) -> None:
    """Load the routes into the gateway's etcd, in a process whose settings name Azure."""
    environment = {
        **os.environ,
        "WINDOPS_KUBE_CONTEXT": context,
        "WINDOPS_PUBLIC_URL": public_url,
        "WINDOPS_ALLOWED_ORIGINS": public_url,
    }
    result = subprocess.run(
        [sys.executable, "-m", "scripts.setup.azure_routes", vault],
        cwd=REPOSITORY, env=environment, check=False,
    )  # fmt: skip
    if result.returncode != 0:
        raise AzureError("Loading the gateway's routes failed: its output says why")


# ------------------------------------------------------------------------------------------ prove


def public_certificate(vault: str) -> str:
    """App Gateway's certificate, as PEM, to trust it alone: Key Vault signed it itself."""
    der = az("keyvault", "certificate", "show", "--vault-name", vault,
             "--name", PUBLIC_CERTIFICATE, "--query", "cer", "--output", "tsv")  # fmt: skip
    body = base64.encodebytes(base64.b64decode(der.strip())).decode()
    return f"-----BEGIN CERTIFICATE-----\n{body}-----END CERTIFICATE-----\n"


def trusting(certificate: str) -> ssl.SSLContext:
    context = ssl.create_default_context(cadata=certificate)
    # The certificate is its own anchor, though it is not a CA's.
    context.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN
    return context


def backend_health(config: dict[str, Any], outputs: dict[str, Any]) -> str:
    answer = az_json(
        "network", "application-gateway", "show-backend-health",
        "--resource-group", outputs["computeResourceGroup"],
        "--name", f"agw-windops-{config['environment']}",
    )  # fmt: skip
    servers = [
        server
        for pool in (answer or {}).get("backendAddressPools", [])
        for settings in pool.get("backendHttpSettingsCollection", [])
        for server in settings.get("servers", [])
    ]
    return str(servers[0].get("health", "Unknown")) if servers else "Unknown"


def wait_until_healthy(config: dict[str, Any], outputs: dict[str, Any], seconds: int = 300) -> str:
    """App Gateway probes every 30 seconds, so a new backend takes a minute or two."""
    deadline = time.monotonic() + seconds
    health = backend_health(config, outputs)
    while health != "Healthy" and time.monotonic() < deadline:
        time.sleep(15)
        health = backend_health(config, outputs)
    return health


def prove_edge(config: dict[str, Any], outputs: dict[str, Any], check: Check) -> None:
    import httpx

    fqdn = outputs["gatewayFqdn"]
    base = f"https://{fqdn}"
    health = wait_until_healthy(config, outputs)
    check(health == "Healthy", f"App Gateway finds APISIX healthy at {INTERNAL_IP} ({health})")
    with httpx.Client(verify=trusting(public_certificate(outputs["keyVaultName"])),
                      timeout=20, follow_redirects=False) as client:  # fmt: skip
        page = client.get(f"{base}/")
        check(
            page.status_code == 200 and "text/html" in page.headers.get("content-type", ""),
            f"The console is served through the WAF at {base}",
        )
        check(
            "max-age=" in page.headers.get("strict-transport-security", ""),
            "Answers through the WAF carry the gateway's security headers",
        )
        settings = client.get(f"{base}/config.json")
        check(
            settings.status_code == 200 and json.loads(settings.text).get("realm") == REALM,
            "The console's settings name the windops realm",
        )
        discovery = client.get(f"{base}/auth/realms/{REALM}/.well-known/openid-configuration")
        issuer = json.loads(discovery.text).get("issuer") if discovery.status_code == 200 else None
        check(
            issuer == f"{base}/auth/realms/{REALM}",
            "Keycloak answers through the WAF, as the issuer of the public address",
        )
        api = client.get(f"{base}/api/v1/me")
        check(api.status_code == 401, f"The API wants a token ({api.status_code})")
        attack = client.get(f"{base}/", params={"q": "<script>alert(1)</script>"})
        check(
            attack.status_code == 403, f"The WAF refuses a script injection ({attack.status_code})"
        )
    with httpx.Client(timeout=20, follow_redirects=False) as plain:
        redirect = plain.get(f"http://{fqdn}/")
    check(
        redirect.status_code in (301, 308)
        and redirect.headers.get("location", "").startswith(f"https://{fqdn}"),
        "Plain HTTP is redirected to HTTPS",
    )
