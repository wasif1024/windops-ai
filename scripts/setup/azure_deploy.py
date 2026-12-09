#!/usr/bin/env python3
"""Create, pause and delete WindOps AI's Azure resources, from the Bicep (M4A.6).

    make azure-plan      # what would change, creating nothing (COMPUTE=1 adds AKS)
    make azure-up        # the data group, then the compute group
    make azure-platform  # the services onto the cluster (scripts/setup/azure_platform.py)
    make azure-prove     # the nodes, Service Bus, and the services with Workload ID and telemetry
    make azure-down      # delete the compute group and stop PostgreSQL: data stays
    make azure-stop-postgres  # stop PostgreSQL if no cluster uses it: Azure restarts it weekly
    make azure-logs      # the cluster's container logs, kept in Log Analytics after it is deleted
    make azure-destroy   # delete both groups and the budget

docs/azure-plan.md sizes and prices what this creates.

It signs in with your Azure CLI session (az login), never a stored credential. Every value comes
from .env: AZURE_SUBSCRIPTION_ID, AZURE_ALERT_EMAIL and the optional AZURE_* settings beside them.
`up`, `down` and `destroy` show what they will do and ask before doing it.

Two certificates are made once and kept in Key Vault:

- the internal CA, which cert-manager issues every in-cluster certificate from, so App Gateway
  can trust APISIX's certificate across rebuilt clusters;
- App Gateway's HTTPS certificate, self-signed by Key Vault for the gateway's Azure DNS name, so
  a browser warns until a domain and a public CA replace it.
"""

import argparse
import base64
import datetime
import ipaddress
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from scripts.lib import settings
from scripts.lib.tls_client import trust_public_roots

REPOSITORY = Path(__file__).resolve().parents[2]
TEMPLATE = REPOSITORY / "infrastructure" / "azure" / "bicep" / "main.bicep"
# Outputs such as client IDs: not secrets, but they name your subscription, so git ignores them.
OUTPUTS = REPOSITORY / ".azure"
# Key Vault secret names, not secrets.
CA_SECRET = "windops-internal-ca"  # noqa: S105
GATEWAY_CERTIFICATE = "windops-gateway-tls"
PROVIDERS = (
    "Microsoft.ContainerService",
    "Microsoft.Compute",
    "Microsoft.Network",
    "Microsoft.DBforPostgreSQL",
    "Microsoft.KeyVault",
    "Microsoft.ContainerRegistry",
    "Microsoft.ServiceBus",
    "Microsoft.ManagedIdentity",
    "Microsoft.OperationalInsights",
    "Microsoft.Insights",
    "Microsoft.Monitor",
    "Microsoft.Dashboard",
    "Microsoft.AlertsManagement",
    "Microsoft.Security",
    "Microsoft.Consumption",
)
# Azure Resource Manager's states for a deployment that has not finished.
RUNNING = {"Accepted", "Running", "Canceling"}
COST = "Compute costs about $1.25 an hour while it runs; the data group about $20 a month."
# Key Vault's data-plane roles take a few minutes to reach a new vault.
ROLE_WAIT_SECONDS, ROLE_ATTEMPTS = 15, 20


class AzureError(RuntimeError):
    pass


def az(*arguments: str, capture: bool = True) -> str:
    result = subprocess.run(
        ["az", *arguments, "--only-show-errors"], capture_output=capture, text=True, check=False
    )
    if result.returncode != 0:
        raise AzureError((result.stderr or "").strip() or f"az {arguments[0]} failed")
    return (result.stdout or "").strip()


def az_json(*arguments: str) -> Any:
    text = az(*arguments, "--output", "json")
    return json.loads(text) if text else None


# ------------------------------------------------------------------------------------ settings


#: Some networks block one of these, so each is asked in turn until one answers.
IP_SERVICES = (
    "https://api.ipify.org",
    "https://checkip.amazonaws.com",
    "https://icanhazip.com",
)


def public_ip() -> str:
    """This machine's public IPv4 address, over HTTPS with verified certificates."""
    import ssl

    context = ssl.create_default_context(cafile=trust_public_roots())
    failures = []
    for service in IP_SERVICES:
        try:
            # The services are the fixed HTTPS addresses above.
            with urllib.request.urlopen(service, timeout=10, context=context) as answer:  # noqa: S310
                body: bytes = answer.read()
            return str(ipaddress.IPv4Address(body.decode().strip()))
        except (OSError, ValueError) as error:
            failures.append(f"{service}: {error}")
    raise AzureError("Could not find this machine's public address: " + "; ".join(failures))


def ip_ranges(value: str) -> list[str]:
    """AZURE_OPERATOR_IP_RANGES, comma separated, each an IPv4 address or CIDR range."""
    ranges = [item.strip() for item in value.split(",") if item.strip()]
    for item in ranges:
        network = ipaddress.ip_network(item, strict=False)
        if network.version != 4:
            raise ValueError(f"Not IPv4, which Azure's firewalls need: {item}")
    return ranges


def deployment_settings(deploys: bool = True) -> dict[str, Any]:
    """`deploys` is False for the commands that only read or stop, which need no alert email."""
    values = settings.load()
    email = values.get("AZURE_ALERT_EMAIL", "")
    if deploys and "@" not in email:
        raise AzureError("Set AZURE_ALERT_EMAIL in .env: budget and alert emails go there")
    return {
        "subscription": settings.get("AZURE_SUBSCRIPTION_ID"),
        "location": values.get("AZURE_LOCATION") or "swedencentral",
        "environment": values.get("AZURE_ENVIRONMENT") or "staging",
        "budget": int(values.get("AZURE_BUDGET_USD") or 100),
        "email": email,
        "ranges": merged_ranges(values.get("AZURE_OPERATOR_IP_RANGES", ""), public_ip()),
        "configured_ranges": ip_ranges(values.get("AZURE_OPERATOR_IP_RANGES", "")),
        "operator": values.get("AZURE_OPERATOR_OBJECT_ID", ""),
        "pipeline": values.get("AZURE_PIPELINE_PRINCIPAL_ID", ""),
    }


def merged_ranges(configured: str, current: str) -> list[str]:
    """The configured ranges, and the address this runs from, so a pipeline agent can reach in."""
    ranges = ip_ranges(configured)
    if not any(ipaddress.ip_address(current) in ipaddress.ip_network(r) for r in ranges):
        ranges.append(current)
    return ip_ranges(",".join(ranges))


def operator_object_id(config: dict[str, Any]) -> str:
    """The person the deployment is for. A pipeline signs in as itself, so it is set there."""
    if config["operator"]:
        return str(config["operator"])
    signed_in = az_json("account", "show", "--query", "user")
    if signed_in.get("type") != "user":
        raise AzureError("Signed in as a service principal: set AZURE_OPERATOR_OBJECT_ID")
    return az("ad", "signed-in-user", "show", "--query", "id", "--output", "tsv")


def parameters(config: dict[str, Any], operator: str, **extra: Any) -> list[str]:
    """The template's parameters, each as name=value, with JSON for arrays and booleans."""
    values: dict[str, Any] = {
        "location": config["location"],
        "environment": config["environment"],
        "operatorIpRanges": config["ranges"],
        "operatorObjectId": operator,
        "pipelinePrincipalId": config.get("pipeline", ""),
        "alertEmail": config["email"],
        "budgetAmount": config["budget"],
        **extra,
    }
    out = []
    for name, value in values.items():
        text = value if isinstance(value, str) else json.dumps(value)
        out.append(f"{name}={text}")
    return out


def budget_start(config: dict[str, Any]) -> str:
    """The existing budget's start date, or "" when there is none yet.

    Azure refuses to change a budget's start date. The template starts a new budget in the current
    month, so from the month after it was made every deploy failed ("Start date of budgets cannot
    be updated"), as one did on 2026-12-03. An existing budget keeps the start it has.
    """
    try:
        start = az(
            "consumption", "budget", "show", "--subscription", config["subscription"],
            "--budget-name", f"budget-windops-{config['environment']}",
            "--query", "timePeriod.startDate", "--output", "tsv",
        )  # fmt: skip
    except AzureError:
        return ""
    return start[:10]


def deploy(
    config: dict[str, Any], operator: str, what_if: bool, validate: bool = False, **extra: Any
) -> dict[str, Any]:
    """Create the deployment, or show what it would change. `validate` also runs Azure's own
    preflight checks, such as name lengths, which what-if does not."""
    start = budget_start(config)
    if start:
        extra.setdefault("budgetStartDate", start)
    command = "what-if" if what_if else "create"
    arguments = [
        "deployment", "sub", command,
        "--subscription", config["subscription"],
        "--location", config["location"],
        "--name", f"windops-{config['environment']}",
        "--template-file", str(TEMPLATE),
        "--parameters", *parameters(config, operator, **extra),
    ]  # fmt: skip
    if what_if:
        if validate:
            checked = [*arguments]
            checked[2] = "validate"
            az(*checked, "--output", "none")
            print("Azure's preflight validation passed")
        az(*arguments, "--result-format", "ResourceIdOnly", capture=False)
        return {}
    result = az_json(*arguments)
    return {name: item["value"] for name, item in result["properties"]["outputs"].items()}


def unregistered_providers(subscription: str) -> list[str]:
    states = az_json(
        "provider", "list", "--subscription", subscription,
        "--query", "[].{name:namespace, state:registrationState}",
    )  # fmt: skip
    registered = {item["name"].lower() for item in states if item["state"] == "Registered"}
    return [name for name in PROVIDERS if name.lower() not in registered]


def register_providers(subscription: str) -> None:
    """Registering lets the subscription create a kind of resource. It is free, and creates none."""
    for name in unregistered_providers(subscription):
        print(f"Registering {name}")
        az("provider", "register", "--namespace", name, "--subscription", subscription, "--wait")


def confirm(question: str, expected: str = "yes") -> None:
    answer = input(f"{question} Type {expected} to go on: ").strip()
    if answer != expected:
        raise AzureError("Stopped: nothing was changed")


# ---------------------------------------------------------------------------------- certificates


def make_ca(environment: str, now: datetime.datetime | None = None) -> str:
    """A new internal CA, as one PEM holding its certificate and then its key."""
    now = now or datetime.datetime.now(datetime.UTC)
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name(
        [x509.NameAttribute(NameOID.COMMON_NAME, f"WindOps internal CA ({environment})")]
    )
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(days=3650))
        .add_extension(x509.BasicConstraints(ca=True, path_length=1), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True, key_cert_sign=True, crl_sign=True,
                content_commitment=False, key_encipherment=False, data_encipherment=False,
                key_agreement=False, encipher_only=False, decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .sign(key, hashes.SHA256())
    )  # fmt: skip
    return (
        certificate.public_bytes(serialization.Encoding.PEM)
        + key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    ).decode()


def certificate_der_base64(pem: str) -> str:
    """The certificate in a PEM, as App Gateway's trusted root takes it: base64 of its DER."""
    certificate = x509.load_pem_x509_certificate(pem.encode())
    return base64.b64encode(certificate.public_bytes(serialization.Encoding.DER)).decode()


def with_role_wait(action: Any) -> Any:
    """Retry while a just-granted Key Vault role is still reaching the vault."""
    for attempt in range(ROLE_ATTEMPTS):
        try:
            return action()
        except AzureError as error:
            if "Forbidden" not in str(error) or attempt == ROLE_ATTEMPTS - 1:
                raise
            time.sleep(ROLE_WAIT_SECONDS)
    return None


def secret_exists(vault: str, name: str) -> bool:
    found = az_json(
        "keyvault", "secret", "list", "--vault-name", vault, "--query", f"[?name=='{name}']"
    )
    return bool(found)


def ensure_ca(vault: str, environment: str) -> str:
    """The internal CA's certificate, as base64 DER, made and stored the first time."""
    if not with_role_wait(lambda: secret_exists(vault, CA_SECRET)):
        print("Making the internal CA, kept in Key Vault")
        pem = make_ca(environment)
        az(
            "keyvault", "secret", "set", "--vault-name", vault, "--name", CA_SECRET,
            "--content-type", "application/x-pem-file", "--value", pem, "--output", "none",
        )  # fmt: skip
    pem = az("keyvault", "secret", "show", "--vault-name", vault, "--name", CA_SECRET,
             "--query", "value", "--output", "tsv")  # fmt: skip
    return certificate_der_base64(pem)


def gateway_fqdn(vault: str, location: str, environment: str) -> str:
    """The gateway's Azure DNS name, from the same suffix as the vault (edge.bicep)."""
    suffix = vault.rsplit("-", 1)[-1]
    return f"windops-{environment}-{suffix}.{location}.cloudapp.azure.com"


def certificate_policy(fqdn: str) -> dict[str, Any]:
    return {
        "issuerParameters": {"name": "Self"},
        "keyProperties": {"exportable": True, "keyType": "EC", "curve": "P-256", "reuseKey": False},
        "secretProperties": {"contentType": "application/x-pkcs12"},
        "x509CertificateProperties": {
            "subject": f"CN={fqdn}",
            "subjectAlternativeNames": {"dnsNames": [fqdn]},
            "validityInMonths": 12,
            "keyUsage": ["digitalSignature", "keyAgreement"],
            "ekus": ["1.3.6.1.5.5.7.3.1"],
        },
        "lifetimeActions": [
            {"trigger": {"daysBeforeExpiry": 30}, "action": {"actionType": "AutoRenew"}}
        ],
    }


def ensure_gateway_certificate(vault: str, fqdn: str) -> str:
    """App Gateway's HTTPS certificate, by its versionless secret URI, so renewals apply."""
    existing = az_json("keyvault", "certificate", "list", "--vault-name", vault,
                       "--query", f"[?name=='{GATEWAY_CERTIFICATE}']")  # fmt: skip
    if not existing:
        print(f"Making App Gateway's certificate for {fqdn}")
        policy = json.dumps(certificate_policy(fqdn))
        az("keyvault", "certificate", "create", "--vault-name", vault,
           "--name", GATEWAY_CERTIFICATE, "--policy", policy, "--output", "none")  # fmt: skip
    return f"https://{vault}.vault.azure.net/secrets/{GATEWAY_CERTIFICATE}"


# --------------------------------------------------------------------------------------- commands


def recover_deleted_vault(config: dict[str, Any]) -> None:
    """Purge protection keeps a destroyed vault for 90 days, so take it back, not a new one."""
    prefix = f"kv-windops-{config['environment']}-"
    deleted = az_json("keyvault", "list-deleted", "--subscription", config["subscription"],
                      "--resource-type", "vault", "--query", "[].name") or []  # fmt: skip
    for name in deleted:
        if name.startswith(prefix):
            print(f"Recovering Key Vault {name}, kept since the last destroy")
            az("keyvault", "recover", "--name", name, "--subscription", config["subscription"])


def save_outputs(environment: str, outputs: dict[str, Any]) -> Path:
    OUTPUTS.mkdir(exist_ok=True)
    (OUTPUTS / ".gitignore").write_text("*\n")
    path = OUTPUTS / f"{environment}-outputs.json"
    path.write_text(json.dumps(outputs, indent=2) + "\n")
    return path


COMPUTE_BICEP = REPOSITORY / "infrastructure" / "azure" / "bicep" / "modules" / "compute.bicep"


def node_pools(source: str | None = None) -> list[tuple[str, int]]:
    """Each AKS pool's VM size and the most nodes it can have, from compute.bicep."""
    text = source if source is not None else COMPUTE_BICEP.read_text()
    pools = []
    for block in text.split("vmSize: ")[1:]:
        pool = block.split("}")[0]
        nodes = re.search(r"maxCount: (\d+)", pool) or re.search(r"\bcount: (\d+)", pool)
        if nodes is None:
            raise AzureError(f"No node count in compute.bicep for {pool.split()[0]}")
        pools.append((pool.split("'")[1], int(nodes.group(1))))
    return pools


# Each size the node pools use: its VM family, as Azure's quotas name it, and its vCPUs. A test
# holds compute.bicep's sizes to this table. Looking them up instead takes minutes a size.
NODE_SIZES = {
    "Standard_D2ds_v4": ("standardDDSv4Family", 2),
    "Standard_D4ds_v4": ("standardDDSv4Family", 4),
}


def vcpus_needed(pools: list[tuple[str, int]]) -> dict[str, int]:
    """vCPUs needed per VM family with every pool at its most nodes."""
    needed: dict[str, int] = {}
    for size, nodes in pools:
        family, vcpus = NODE_SIZES[size]
        needed[family] = needed.get(family, 0) + vcpus * nodes
    return needed


def quota_shortfalls(needed: dict[str, int], usage: list[dict[str, Any]]) -> list[str]:
    """Families, and the regional total, without enough vCPU quota left."""
    left = {
        item["name"]["value"].lower(): int(item["limit"]) - int(item["currentValue"])
        for item in usage
    }
    short = []
    for family, count in [*needed.items(), ("cores", sum(needed.values()))]:
        if left.get(family.lower(), 0) < count:
            short.append(f"{family}: {count} vCPUs needed, {left.get(family.lower(), 0)} left")
    return short


def check_quota(config: dict[str, Any]) -> None:
    """AKS fails late, after the data group, when a node pool's VM family has no quota. New
    subscriptions have none for some families, so this checks first, creating nothing."""
    needed = vcpus_needed(node_pools())
    usage = az_json("vm", "list-usage", "--location", config["location"],
                    "--subscription", config["subscription"]) or []  # fmt: skip
    short = quota_shortfalls(needed, usage)
    if short:
        raise AzureError(
            f"Not enough vCPU quota for AKS in {config['location']} ({'; '.join(short)}). "
            "Ask for more under Quotas in the Azure portal, or use another VM family."
        )
    print(f"vCPU quota is enough for AKS at its most nodes: {needed}")


def plan(config: dict[str, Any], compute: bool) -> int:
    operator = operator_object_id(config)
    missing = unregistered_providers(config["subscription"])
    if missing:
        print("Not registered yet, so `up` registers them first, which is free:")
        for name in missing:
            print(f"  {name}")
    # Two kinds of change show as unsupported: those named after an identity made in the same run.
    if compute and not missing:
        check_quota(config)
    deploy(config, operator, what_if=True, validate=True, deployCompute=compute)
    print(COST if compute else "The data group alone costs about $20 a month.")
    return 0


def up(config: dict[str, Any], assume_yes: bool) -> int:
    print(
        f"This creates WindOps AI in {config['location']}, subscription {config['subscription']}."
    )
    print(COST)
    print(f"Allowed to the cluster API, Key Vault and Service Bus: {', '.join(config['ranges'])}")
    if not assume_yes:
        confirm("Create it?")
    operator = operator_object_id(config)
    register_providers(config["subscription"])
    recover_deleted_vault(config)
    start_postgres(config)
    check_quota(config)
    print("Creating the data resource group")
    outputs = deploy(config, operator, what_if=False, deployCompute=False)
    vault = outputs["keyVaultName"]
    trusted_root = ensure_ca(vault, config["environment"])
    certificate = ensure_gateway_certificate(
        vault, gateway_fqdn(vault, config["location"], config["environment"])
    )
    print("Creating the compute resource group: AKS takes about 10 minutes")
    outputs = deploy(
        config, operator, what_if=False, deployCompute=True,
        gatewayCertificateUri=certificate, gatewayTrustedRootCertificate=trusted_root,
    )  # fmt: skip
    path = save_outputs(config["environment"], outputs)
    keep_one_rule_each(config, outputs)
    context = use_cluster(config, outputs)
    print(f"Done. Outputs in {path.relative_to(REPOSITORY)}; kubectl context {context}.")
    print(f"Gateway: https://{outputs['gatewayFqdn']}. Run `make azure-down` when finished.")
    return 0


def down(config: dict[str, Any], assume_yes: bool) -> int:
    environment = config["environment"]
    compute = f"rg-windops-{environment}-compute"
    print(f"This deletes {compute} (AKS and App Gateway) and stops PostgreSQL. Data stays.")
    if not assume_yes:
        confirm("Delete the compute?")
    subscription = config["subscription"]
    stop_deployment(config)
    if az("group", "exists", "--name", compute, "--subscription", subscription) == "true":
        remove_grafana_access(subscription, compute)
        print(f"Deleting {compute}: about 10 minutes")
        az("group", "delete", "--name", compute, "--subscription", subscription, "--yes")
    data = f"rg-windops-{environment}-data"
    if az("group", "exists", "--name", data, "--subscription", subscription) != "true":
        # A run rejected or cancelled before it deployed: nothing to stop, and nothing to create.
        print(f"{data} does not exist: nothing is running.")
        return 0
    print("Removing the cluster's and this machine's addresses from the firewalls")
    # Only the configured ranges stay: an agent's address is needed only while it deploys.
    kept = {**config, "ranges": config["configured_ranges"] or config["ranges"]}
    deploy(kept, operator_object_id(config), what_if=False, deployCompute=False)
    stop_postgres(config)
    print("Done: about $20 a month until `make azure-up`.")
    return 0


def remove_grafana_access(subscription: str, compute: str) -> None:
    """Grafana's read roles are in the data group, but Grafana goes with the compute: remove them
    first, or each run would leave two more behind for an identity that no longer exists."""
    principals = az_json(
        "resource", "list", "--subscription", subscription, "--resource-group", compute,
        "--resource-type", "Microsoft.Dashboard/grafana", "--query", "[].identity.principalId",
    ) or []  # fmt: skip
    for principal in principals:
        ids = az_json("role", "assignment", "list", "--subscription", subscription, "--all",
                      "--assignee", principal, "--query", "[].id") or []  # fmt: skip
        if ids:
            print(f"Removing Grafana's {len(ids)} role assignments")
            az("role", "assignment", "delete", "--subscription", subscription, "--ids", *ids)


def start_postgres(config: dict[str, Any], wait_seconds: int = 900) -> None:
    """Start PostgreSQL if `down` stopped it, and wait until it is Ready.

    Azure refuses every change to a server that is not running, even one that changes nothing, so
    a deploy reaching a stopped server fails ("Only compute related change is allowed, when the
    server is in stopped state"). On 2026-11-13 one did: the server was not yet "Stopped" when this
    looked, so it was not started. Now a server stopping, starting or updating is waited for, a
    stopped one is started, and this returns only once every server is Ready.
    """
    data, subscription = f"rg-windops-{config['environment']}-data", config["subscription"]
    if az("group", "exists", "--name", data, "--subscription", subscription) != "true":
        return
    deadline = time.monotonic() + wait_seconds
    while True:
        servers = az_json(
            "postgres", "flexible-server", "list", "--resource-group", data,
            "--subscription", subscription, "--query", "[].{n:name, s:state}",
        ) or []  # fmt: skip
        waiting = [s for s in servers if s["s"] != "Ready"]
        if not waiting:
            return
        for server in waiting:
            if server["s"] == "Stopped":
                print(f"Starting PostgreSQL {server['n']}: about 5 minutes", flush=True)
                az("postgres", "flexible-server", "start", "--resource-group", data,
                   "--name", server["n"], "--subscription", subscription)  # fmt: skip
            else:
                print(f"PostgreSQL {server['n']} is {server['s']}: waiting", flush=True)
        if time.monotonic() > deadline:
            states = ", ".join(f"{s['n']} {s['s']}" for s in waiting)
            raise AzureError(f"PostgreSQL did not become Ready in {wait_seconds} s: {states}")
        time.sleep(20)


def stop_postgres(config: dict[str, Any]) -> int:
    """Stop PostgreSQL if it runs with no cluster to use it.

    Azure starts a stopped server again after 7 days, so the daily pipeline runs this. While the
    compute is up, the server is in use, so it is left running.
    """
    environment, subscription = config["environment"], config["subscription"]
    data = f"rg-windops-{environment}-data"
    if az("group", "exists", "--name", data, "--subscription", subscription) != "true":
        print(f"{data} does not exist: nothing to stop.")
        return 0
    compute = f"rg-windops-{environment}-compute"
    if az("group", "exists", "--name", compute, "--subscription", subscription) == "true":
        print(f"{compute} exists, so PostgreSQL is in use: left running.")
        return 0
    servers = az_json(
        "postgres", "flexible-server", "list", "--resource-group", data,
        "--subscription", subscription, "--query", "[].{n:name, s:state}",
    )  # fmt: skip
    for server in servers:
        if server["s"] == "Ready":
            print(f"Stopping {server['n']}. Azure starts it again after 7 days")
            az("postgres", "flexible-server", "stop", "--resource-group", data,
               "--name", server["n"], "--subscription", subscription)  # fmt: skip
        else:
            print(f"{server['n']} is {server['s']}")
    return 0


def stop_deployment(config: dict[str, Any], wait_seconds: int = 900) -> None:
    """Cancel a deployment still running in Azure, as one does after its pipeline job is cancelled.

    Cancelling a job stops only the agent: Azure Resource Manager carries on creating resources.
    Deleting the compute group under it would race with it, so it is stopped first.
    """
    name, subscription = f"windops-{config['environment']}", config["subscription"]

    def state() -> str:
        return az(
            "deployment", "sub", "list", "--subscription", subscription,
            "--query", f"[?name=='{name}'].properties.provisioningState | [0]", "--output", "tsv",
        )  # fmt: skip

    if state() not in RUNNING - {"Canceling"}:
        return
    print(f"Cancelling the deployment {name}, which is still running in Azure")
    az("deployment", "sub", "cancel", "--name", name, "--subscription", subscription)
    deadline = time.monotonic() + wait_seconds
    while state() in RUNNING:
        if time.monotonic() > deadline:
            raise AzureError(f"{name} is still running after {wait_seconds} seconds")
        time.sleep(15)


def deployed_outputs(config: dict[str, Any]) -> dict[str, Any]:
    """The last deployment's outputs, from Azure, so any machine or pipeline job can read them."""
    found = az_json(
        "deployment", "sub", "show", "--subscription", config["subscription"],
        "--name", f"windops-{config['environment']}", "--query", "properties.outputs",
    )  # fmt: skip
    return {name: item["value"] for name, item in (found or {}).items()}


def use_cluster(config: dict[str, Any], outputs: dict[str, Any]) -> str:
    """A kubectl context for the cluster, signed in through kubelogin with the CLI's session."""
    context = f"windops-aks-{config['environment']}"
    az(
        "aks", "get-credentials", "--subscription", config["subscription"],
        "--resource-group", outputs["computeResourceGroup"], "--name", outputs["clusterName"],
        "--context", context, "--overwrite-existing",
    )  # fmt: skip
    if shutil.which("kubelogin") is None:
        raise AzureError("kubectl needs kubelogin for Entra sign-in: run az aks install-cli")
    subprocess.run(["kubelogin", "convert-kubeconfig", "--login", "azurecli"], check=True)
    return context


def host_ranges(addresses: Sequence[str]) -> set[str]:
    """Addresses as single-host or wider networks, so 1.2.3.4 and 1.2.3.4/32 compare equal."""
    return {str(ipaddress.ip_network(item, strict=False)) for item in addresses}


def allow_this_machine(config: dict[str, Any], outputs: dict[str, Any]) -> None:
    """Let this machine through the cluster API's, Key Vault's and Service Bus's firewalls.

    Each pipeline stage runs on a new agent, with a new address, and only `up`'s was allowed.
    `make azure-down` removes the address again, keeping only AZURE_OPERATOR_IP_RANGES.
    """
    address = public_ip()
    if any(ipaddress.ip_address(address) in ipaddress.ip_network(r)
           for r in config["configured_ranges"]):  # fmt: skip
        return
    cidr = f"{address}/32"
    common = ["--subscription", config["subscription"]]
    cluster = [
        "--resource-group",
        outputs["computeResourceGroup"],
        "--name",
        outputs["clusterName"],
    ]
    vault = ["--name", outputs["keyVaultName"]]
    bus = [
        "--resource-group", outputs["dataResourceGroup"],
        "--namespace-name", outputs["serviceBusNamespace"].split(".", 1)[0],
    ]  # fmt: skip

    allowed = az_json("aks", "show", *common, *cluster,
                      "--query", "apiServerAccessProfile.authorizedIpRanges") or []  # fmt: skip
    if cidr not in host_ranges(allowed):
        print(f"Allowing {address} to the cluster API: about 3 minutes")
        az("aks", "update", *common, *cluster,
           "--api-server-authorized-ip-ranges", ",".join([*allowed, cidr]))  # fmt: skip
    rules = az_json("keyvault", "network-rule", "list", *common, *vault,
                    "--query", "ipRules[].value") or []  # fmt: skip
    if cidr not in host_ranges(rules):
        print(f"Allowing {address} to Key Vault")
        az("keyvault", "network-rule", "add", *common, *vault, "--ip-address", cidr)
    rules = az_json("servicebus", "namespace", "network-rule-set", "show", *common, *bus,
                    "--query", "ipRules[].ipMask") or []  # fmt: skip
    if cidr not in host_ranges(rules):
        print(f"Allowing {address} to Service Bus")
        az("servicebus", "namespace", "network-rule-set", "ip-rule", "add", *common, *bus,
           "--ip-rule", f"ip-address={address}", "action=Allow")  # fmt: skip
    # Network rules take a little while to reach each service.
    time.sleep(30)


def servicebus_place(config: dict[str, Any], outputs: dict[str, Any]) -> list[str]:
    from scripts.setup.azure_servicebus import where

    namespace = outputs["serviceBusNamespace"].split(".", 1)[0]
    return where(namespace, f"rg-windops-{config['environment']}-data", config["subscription"])


def keep_one_rule_each(config: dict[str, Any], outputs: dict[str, Any]) -> None:
    """Each Service Bus subscription with exactly its own rule, or the deploy fails (ADR 0064)."""
    from scripts.setup.azure_servicebus import keep_one_rule

    print("Checking each Service Bus subscription's rule")
    wrong = keep_one_rule(az, az_json, servicebus_place(config, outputs))
    if wrong:
        raise AzureError("Service Bus subscriptions without their rule: " + "; ".join(wrong))


def prove(config: dict[str, Any]) -> int:
    """What the pipeline checks once the platform is up: the nodes, events on Service Bus, and
    the services, with Workload ID, Key Vault, mutual TLS and Application Insights."""
    outputs = deployed_outputs(config)
    if not outputs.get("clusterName"):
        raise AzureError("No cluster in the last deployment: run `make azure-up` first")
    allow_this_machine(config, outputs)
    context = use_cluster(config, outputs)
    nodes = subprocess.run(
        ["kubectl", "--context", context, "get", "nodes", "--no-headers"],
        capture_output=True, text=True, check=False,
    )  # fmt: skip
    ready = [line for line in nodes.stdout.splitlines() if " Ready " in f" {line} "]
    if nodes.returncode != 0 or len(ready) < 2:
        raise AzureError(f"The cluster's two nodes are not Ready: {nodes.stderr or nodes.stdout}")
    print(f"PASS {len(ready)} AKS nodes are Ready")
    from scripts.setup.azure_servicebus import problems

    wrong = problems(az_json, servicebus_place(config, outputs))
    if wrong:
        raise AzureError("Service Bus subscriptions without their rule: " + "; ".join(wrong))
    print("PASS each Service Bus subscription has exactly its own rule, so receives its events")
    # The same five-scenario contract NATS passes, on the deployed namespace (M4A.3).
    check = subprocess.run(
        [sys.executable, "-m", "scripts.checks.data.servicebus"],
        env={**os.environ, "WINDOPS_SERVICEBUS_NAMESPACE": outputs["serviceBusNamespace"]},
        cwd=REPOSITORY, check=False,
    )  # fmt: skip
    if check.returncode != 0:
        raise AzureError("Events on the deployed Service Bus failed their contract")
    from scripts.setup.azure_platform import prove_platform

    prove_platform(outputs, context, config)
    return 0


def platform(config: dict[str, Any]) -> int:
    """Deploy the services onto the cluster `up` made (scripts/setup/azure_platform.py)."""
    from scripts.setup.azure_platform import deploy_platform

    outputs = deployed_outputs(config)
    if not outputs.get("clusterName"):
        raise AzureError("No cluster in the last deployment: run `make azure-up` first")
    allow_this_machine(config, outputs)
    return deploy_platform(config, outputs, use_cluster(config, outputs))


def keys(config: dict[str, Any], chosen: Sequence[str]) -> int:
    """Put the provider keys named into Key Vault, from .env; the next deploy mounts them."""
    from scripts.lib import settings
    from scripts.setup.azure_services import upload_provider_keys

    vault = deployed_outputs(config).get("keyVaultName")
    if not vault:
        raise AzureError("No Key Vault in the last deployment: run `make azure-up` first")
    for name in upload_provider_keys(vault, settings.load(), chosen):
        print(f"Put {name} in {vault}")
    print("The next pipeline run gives them to the services that use them")
    return 0


def demo(config: dict[str, Any]) -> int:
    """Seed the demo on the deployed platform, then wait for the simulator (ADR 0063)."""
    from scripts.setup.azure_platform import seed_demo

    outputs = deployed_outputs(config)
    if not outputs.get("clusterName"):
        raise AzureError("No cluster in the last deployment: run `make azure-up` first")
    allow_this_machine(config, outputs)
    return seed_demo(outputs, use_cluster(config, outputs))


def check(config: dict[str, Any], name: str) -> int:
    """Run the smoke test or the full flow against the deployed platform, through the WAF."""
    from scripts.setup.azure_platform import run_check

    outputs = deployed_outputs(config)
    if not outputs.get("clusterName"):
        raise AzureError("No cluster in the last deployment: run `make azure-up` first")
    allow_this_machine(config, outputs)
    return run_check(name, config, outputs, use_cluster(config, outputs))


def migrate(config: dict[str, Any]) -> int:
    """Each service's migrations against the deployed platform, before a release rolls."""
    from scripts.setup.azure_platform import image_tag
    from scripts.setup.azure_platform import migrate as run_migrations

    outputs = deployed_outputs(config)
    if not outputs.get("clusterName"):
        raise AzureError("No cluster in the last deployment: run `make azure-up` first")
    allow_this_machine(config, outputs)
    run_migrations(use_cluster(config, outputs), outputs["registryName"], image_tag())
    return 0


def release(config: dict[str, Any]) -> int:
    """Roll every Deployment to a new revision with no downtime, then release a broken Web BFF,
    which must be rolled back (ADR 0067)."""
    from scripts.setup.azure_platform import image_tag, run_check

    outputs = deployed_outputs(config)
    if not outputs.get("clusterName"):
        raise AzureError("No cluster in the last deployment: run `make azure-up` first")
    allow_this_machine(config, outputs)
    label = f"{image_tag()}-{os.environ.get('BUILD_BUILDID') or time.strftime('%H%M%S')}"
    return run_check("release", config, outputs, use_cluster(config, outputs), [label])


def logs_query(since: str, pod: str) -> str:
    """Kusto for the workloads' container logs, which Log Analytics keeps after the cluster goes."""
    if not re.fullmatch(r"\d+[mhd]", since) or not re.fullmatch(r"[a-z0-9-]*", pod):
        raise AzureError("--since is like 2h, and --pod is the start of a pod's name")
    query = (
        f"ContainerLogV2 | where TimeGenerated > ago({since}) "
        "| where PodNamespace startswith 'windops-' or PodNamespace == 'cert-manager'"
    )
    if pod:
        query += f" | where PodName startswith '{pod}'"
    return query + " | project TimeGenerated, PodName, LogMessage | order by TimeGenerated asc"


def logs(config: dict[str, Any], since: str = "2h", pod: str = "") -> int:
    """The cluster's container logs from Log Analytics, kept 30 days, even once it is deleted.
    Container insights sends them about 5 minutes after they are written."""
    data = f"rg-windops-{config['environment']}-data"
    workspace = az("resource", "show", "--subscription", config["subscription"],
                   "--resource-group", data, "--name", f"log-windops-{config['environment']}",
                   "--resource-type", "Microsoft.OperationalInsights/workspaces",
                   "--query", "properties.customerId", "--output", "tsv")  # fmt: skip
    found = az_json(
        "rest", "--method", "post",
        "--url", f"https://api.loganalytics.io/v1/workspaces/{workspace}/query",
        "--resource", "https://api.loganalytics.io",
        "--body", json.dumps({"query": logs_query(since, pod)}),
    )  # fmt: skip
    rows = found["tables"][0]["rows"]
    for written, name, message in rows:
        print(f"{written[11:19]} {name}: {message}")
    print(f"{len(rows)} lines, the last {since}")
    return 0


def destroy(config: dict[str, Any], confirmed: str = "") -> int:
    environment, subscription = config["environment"], config["subscription"]
    groups = [f"rg-windops-{environment}-compute", f"rg-windops-{environment}-data"]
    print(
        f"This deletes {' and '.join(groups)}, with every database, image, secret and log in them,"
    )
    print("and the budget. Key Vault keeps the vault for 90 days, and `up` takes it back.")
    expected = f"destroy {environment}"
    if confirmed != environment:
        confirm("Delete everything?", expected=expected)
    for group in groups:
        if az("group", "exists", "--name", group, "--subscription", subscription) == "true":
            print(f"Deleting {group}")
            az("group", "delete", "--name", group, "--subscription", subscription, "--yes")
    az("consumption", "budget", "delete", "--budget-name", f"budget-windops-{environment}",
       "--subscription", subscription)  # fmt: skip
    print("Done. Defender for Containers stays on for the subscription, at no cost with no nodes.")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    plan_parser = commands.add_parser("plan", help="show what would change, creating nothing")
    plan_parser.add_argument("--compute", action="store_true", help="include the compute group")
    for name in ("up", "down"):
        commands.add_parser(name).add_argument("--yes", action="store_true", help="do not ask")
    commands.add_parser("platform", help="deploy the services onto the cluster")
    commands.add_parser("demo", help="seed the demo on the deployed platform")
    commands.add_parser("prove", help="check the deployed platform")
    commands.add_parser("smoke", help="the smoke test, through the WAF")
    commands.add_parser("flow", help="the full flow from a fault to its closure, through the WAF")
    commands.add_parser("migrate", help="each service's migrations, before a release")
    commands.add_parser("release", help="a rolling release, then a broken one rolled back")
    keys_parser = commands.add_parser("keys", help="put provider keys from .env into Key Vault")
    keys_parser.add_argument("settings", nargs="+", metavar="SETTING", help="like OPENAI_API_KEY")
    commands.add_parser("stop-postgres", help="stop PostgreSQL when no cluster uses it")
    logs_parser = commands.add_parser("logs", help="the cluster's logs, kept after it is deleted")
    logs_parser.add_argument("--since", default="2h", help="how far back, like 30m, 2h or 1d")
    logs_parser.add_argument("--pod", default="", help="only pods whose names start with this")
    commands.add_parser("destroy").add_argument(
        "--confirm", default="", metavar="ENVIRONMENT", help="the environment's name, to not ask"
    )
    arguments = parser.parse_args(argv)
    try:
        config = deployment_settings(deploys=arguments.command in ("plan", "up", "down"))
        az("account", "show", "--subscription", config["subscription"], "--output", "none")
        if arguments.command == "plan":
            return plan(config, arguments.compute)
        if arguments.command == "up":
            return up(config, arguments.yes)
        if arguments.command == "down":
            return down(config, arguments.yes)
        if arguments.command == "platform":
            return platform(config)
        if arguments.command == "demo":
            return demo(config)
        if arguments.command == "prove":
            return prove(config)
        if arguments.command in ("smoke", "flow"):
            return check(config, arguments.command)
        if arguments.command == "migrate":
            return migrate(config)
        if arguments.command == "release":
            return release(config)
        if arguments.command == "keys":
            return keys(config, arguments.settings)
        if arguments.command == "stop-postgres":
            return stop_postgres(config)
        if arguments.command == "logs":
            return logs(config, arguments.since, arguments.pod)
        return destroy(config, arguments.confirm)
    except (AzureError, RuntimeError, ValueError) as error:
        print(error, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
