#!/usr/bin/env python3
"""Deploy WindOps AI's services onto the AKS cluster, after `make azure-up` (M4A.6, ADR 0006).

    make azure-platform

It deploys the services that prove the platform's Azure services, with no stored password:

| Proven | By |
| --- | --- |
| Workload ID to PostgreSQL | Each service's Entra login and database, and its migrations |
| Workload ID to Service Bus | The services publish and receive their events there |
| Key Vault | Every Secret a service reads comes from it, through the Secrets Store CSI driver |
| Mutual TLS | cert-manager issues each service's certificate from the CA kept in Key Vault |
| Azure Monitor | Traces reach Application Insights, and managed Prometheus scrapes the pods |

The gateway and console sit behind the WAF (ADR 0062). In order, it:

1. starts PostgreSQL if `make azure-down` stopped it, as `make azure-up` does too;
2. builds the services' images, scans each, pushes it to the registry, tagged with the commit,
   and signs its digest with the key in Key Vault (ADR 0066);
3. installs Sigstore's policy controller, so only signed images run in the windops namespaces,
   once the network policies are in place;
4. writes each service's settings, Redis login and the internal signing key to Key Vault;
5. installs cert-manager, with the internal CA from Key Vault as its issuer;
6. deploys the Collector for Application Insights, and managed Prometheus's scrape job;
7. deploys Redis, Qdrant and etcd;
8. runs a Job, as PostgreSQL's Entra administrator, that gives each service its database and login;
9. deploys Keycloak and seeds its realm, which writes the Identity Service's client secrets;
10. runs each service's migrations, signed in as the service, then deploys the services. The
   migrations wait for step 9: each Job mounts its service's SecretProviderClass, and a name
   missing from Key Vault fails the mount.

Then `seed_demo`, the pipeline's Demo stage, runs the demo seed against the cluster, as
`make seed-demo` does locally, and starts the simulator its devices are for (ADR 0063). And
`run_check`, the pipeline's Flow stage, runs the smoke test and the full flow from a fault to its
closure, through App Gateway's WAF, as they run locally (ADR 0065).

Every step is safe to repeat.
"""

import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

import yaml

from scripts.lib import settings
from scripts.setup import (
    azure_gateway,
    azure_keycloak,
    azure_services,
    azure_signing,
    azure_stores,
    run_migrations,
)
from scripts.setup.azure_deploy import CA_SECRET, AzureError, az, az_json, start_postgres

REPOSITORY = Path(__file__).resolve().parents[2]
OVERLAY = REPOSITORY / "infrastructure" / "kubernetes" / "overlays" / "azure"
# Default-deny in every namespace, then only the calls each workload makes (ADR 0061).
NETWORK = REPOSITORY / "infrastructure" / "kubernetes" / "overlays" / "azure-network"
MONITORING = REPOSITORY / "infrastructure" / "monitoring" / "azure"
SECURITY = REPOSITORY / "infrastructure" / "security"
# The services this deploys: each needs only PostgreSQL, Service Bus, Key Vault and mutual TLS.
# Each workload's image and manifests, found as `make images` finds them: services/<name>-service
# builds windops-<name>, and mcp-servers/<name>-mcp builds windops-mcp-<name>.
SOURCES = {
    **{
        f"windops-{d.parent.name.removesuffix('-service')}": d.parent
        for d in sorted((REPOSITORY / "services").glob("*/Dockerfile"))
    },
    **{
        f"windops-mcp-{d.parent.name.removesuffix('-mcp')}": d.parent
        for d in sorted((REPOSITORY / "mcp-servers").glob("*/Dockerfile"))
    },
    # Built in its own directory, as `make images` builds it.
    "windops-frontend": REPOSITORY / "frontend",
    # Built from the repository's root, as it shares the uv workspace.
    "windops-simulator": REPOSITORY / "simulator",
}
OWN_CONTEXT = frozenset({"windops-frontend"})
# Workloads of the azure overlay not deployed yet: none, since step 5 (ADR 0063).
LATER: frozenset[str] = frozenset()
# Ready only once its turbines have device credentials, which the demo seed gives, so the deploy
# does not wait for it: `azure_deploy demo` does, after the seed.
AFTER_THE_SEED = frozenset({"windops-simulator"})
# The images we build, by their local name; others, such as APISIX's, are used as they are.
LOCAL_REGISTRY = "localhost:5000/"
# The gateway runs APISIX's own image, pinned by its digest, with our configuration.
USED_AS_IS = frozenset({"windops-gateway"})
WORKLOADS = tuple(
    sorted(
        document["metadata"]["name"]
        for document in yaml.safe_load_all(
            subprocess.run(
                ["kubectl", "kustomize", str(OVERLAY)], capture_output=True, text=True, check=True
            ).stdout
        )
        if document
        and document["kind"] == "Deployment"
        and document["metadata"]["name"] not in LATER
    )
)
BUILT = tuple(workload for workload in WORKLOADS if workload not in USED_AS_IS)
SETTINGS_NAMESPACES = ("windops-system", "windops-application", "windops-mcp")
OBSERVABILITY = "windops-observability"
APPLICATION = "windops-application"
DATA = "windops-data"
POSTGRES_ADMIN = "windops-postgres-admin"
SIGNING_KEY = "windops-internal-identity--signing-key"  # a name, not a secret
PLACEHOLDER = re.compile(r"\$\{(AZURE_[A-Z0-9_]+)\}")
CSI_DRIVER = "secrets-store.csi.k8s.io"
# Where the sample caller serves its API: plain HTTP, as the gateway's route reaches it.
CALLER_PORT = 8080
# As every service's own pods run.
RUN_AS_SERVICE = {
    "runAsNonRoot": True,
    "runAsUser": 10001,
    "runAsGroup": 10001,
    "seccompProfile": {"type": "RuntimeDefault"},
}


# ---------------------------------------------------------------------------------------- helpers


def kubectl(context: str, *arguments: str, stdin: str | None = None) -> str:
    result = subprocess.run(
        ["kubectl", "--context", context, *arguments],
        input=stdin, capture_output=True, text=True, check=False,
    )  # fmt: skip
    if result.returncode != 0:
        raise AzureError(f"kubectl {arguments[0]} failed: {result.stderr.strip()}")
    return result.stdout


def apply(context: str, documents: Iterable[dict[str, Any]], *, server_side: bool = False) -> None:
    text = yaml.safe_dump_all(list(documents), sort_keys=False)
    extra = ["--server-side", "--force-conflicts"] if server_side else []
    kubectl(context, "apply", *extra, "--filename=-", stdin=text)


def rendered(directory: Path) -> list[dict[str, Any]]:
    """A Kustomize directory's documents."""
    text = subprocess.run(
        ["kubectl", "kustomize", str(directory)], capture_output=True, text=True, check=True
    ).stdout
    return [document for document in yaml.safe_load_all(text) if document]


def source(workload: str) -> Path:
    """The directory a workload is built from: services/sample-caller-service for
    windops-sample-caller, mcp-servers/tavily-mcp for windops-mcp-tavily."""
    try:
        return SOURCES[workload]
    except KeyError:
        raise AzureError(f"No Dockerfile builds {workload}") from None


def database_name(workload: str) -> str:
    """windops-sample-caller's database is windops_sample_caller, as locally."""
    return workload.replace("-", "_")


def principal_name(workload: str) -> str:
    """A workload's managed identity, and so its PostgreSQL login: id-windops-audit."""
    return f"id-{workload}"


def has_database(workload: str) -> bool:
    deployment = source(workload) / "deploy" / "deployment.yaml"
    return f"name: {workload}-database" in deployment.read_text()


def image_tag() -> str:
    """The commit being deployed, so every image of a release has the same, unique tag."""
    source = (
        os.environ.get("BUILD_SOURCEVERSION")
        or subprocess.run(
            ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True, cwd=REPOSITORY
        ).stdout
    )
    return source.strip()[:12]


def image_reference(registry: str, workload: str, tag: str) -> str:
    return f"{registry}.azurecr.io/{workload}:{tag}"


def client_ids(outputs: dict[str, Any]) -> dict[str, str]:
    return {item["name"]: item["clientId"] for item in outputs["workloadClientIds"]}


def principal_ids(outputs: dict[str, Any]) -> dict[str, str]:
    return {item["name"]: item["principalId"] for item in outputs["workloadClientIds"]}


def placeholder_values(outputs: dict[str, Any]) -> dict[str, str]:
    """The ${AZURE_...} values the generated overlays leave for the deployment."""
    from scripts.generate.azure_overlay import client_id_setting

    values = {
        "AZURE_KEYVAULT_NAME": outputs["keyVaultName"],
        "AZURE_TENANT_ID": outputs["tenantId"],
    }
    for workload, client_id in client_ids(outputs).items():
        values[client_id_setting(workload)] = client_id
    return values


def substitute(document: Any, values: dict[str, str]) -> Any:
    """Fill every ${AZURE_...} placeholder, refusing to apply one with no value."""
    text = json.dumps(document)

    def value(match: re.Match[str]) -> str:
        name = match.group(1)
        if name not in values:
            raise AzureError(f"No value for {name}")
        return values[name]

    return json.loads(PLACEHOLDER.sub(value, text))


# -------------------------------------------------------------------------------------- the steps


def build_and_push(registry: str, tag: str, workload: str, vault: str) -> None:
    """Build the image, then scan it, push it and sign its digest (azure_signing)."""
    reference = image_reference(registry, workload, tag)
    context = source(workload) if workload in OWN_CONTEXT else REPOSITORY
    subprocess.run(
        ["docker", "build", "--quiet", "--platform", "linux/amd64",
         "--file", str(source(workload) / "Dockerfile"), "--tag", reference, "."],
        cwd=context, check=True, stdout=subprocess.DEVNULL,
    )  # fmt: skip
    digest = azure_signing.publish(reference, vault)
    # The registry has it now. A hosted agent's disk holds about 14 GB, which 29 images fill.
    subprocess.run(["docker", "image", "rm", reference], check=False, stdout=subprocess.DEVNULL)
    print(f"Scanned, pushed and signed {reference}@{digest}", flush=True)


def push_images(registry: str, tag: str, vault: str, workloads: Sequence[str] = BUILT) -> None:
    """Build each workload's image for the nodes' platform, scan it, push it, signed in with
    Entra, and sign it with the key in Key Vault. Four at a time, so the platform job stays
    inside its time."""
    from concurrent.futures import ThreadPoolExecutor

    az("acr", "login", "--name", registry)
    azure_signing.ensure_key(vault)
    print(f"Building {len(workloads)} images, four at a time", flush=True)
    with ThreadPoolExecutor(max_workers=4) as pool:
        for future in [pool.submit(build_and_push, registry, tag, w, vault) for w in workloads]:
            future.result()


def spc_objects(document: dict[str, Any]) -> list[str]:
    """The Key Vault secrets a SecretProviderClass reads."""
    objects = yaml.safe_load(document["spec"]["parameters"]["objects"])["array"]
    return [yaml.safe_load(item)["objectName"] for item in objects]


def vault_values(outputs: dict[str, Any]) -> dict[str, str]:
    """Each service's database settings, as its SecretProviderClass names them. None is secret:
    the login is the service's own Entra identity, with no password."""
    values: dict[str, str] = {}
    for workload in DATABASE_WORKLOADS:
        prefix = f"{workload}-database--"
        values |= {
            f"{prefix}host": outputs["postgresHost"],
            f"{prefix}port": "5432",
            f"{prefix}database": database_name(workload),
            f"{prefix}username": principal_name(workload),
        }
    return values


def needed_secrets(documents: Iterable[dict[str, Any]]) -> set[str]:
    return {
        name
        for document in documents
        if document["kind"] == "SecretProviderClass"
        for name in spc_objects(document)
    }


def provided_elsewhere(name: str) -> bool:
    """Secrets written by their own step: each caching service's Redis login (azure_services),
    the Identity Service's Keycloak client, which the realm seed keeps (azure_realm), and the
    gateway's admin key, made once (azure_gateway)."""
    return "-cache--" in name or name in azure_services.SEEDED or name == azure_gateway.ADMIN_KEY


def write_vault(vault: str, documents: Sequence[dict[str, Any]], outputs: dict[str, Any]) -> None:
    """Every secret the deployed services read, so none starts without one."""
    values = vault_values(outputs)
    needed = needed_secrets(documents)
    unknown = {n for n in needed - set(values) - {SIGNING_KEY} if not provided_elsewhere(n)}
    if unknown:
        raise AzureError(f"Nothing provides these Key Vault secrets: {sorted(unknown)}")
    for name in sorted(needed & set(values)):
        az("keyvault", "secret", "set", "--vault-name", vault, "--name", name,
           "--value", values[name], "--output", "none")  # fmt: skip
    existing = az_json("keyvault", "secret", "list", "--vault-name", vault,
                       "--query", f"[?name=='{SIGNING_KEY}']")  # fmt: skip
    if not existing:
        print("Making the internal identity signing key, kept in Key Vault")
        # From a file, so the key never appears in a process listing.
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "key"
            path.touch(mode=0o600)
            path.write_text(secrets.token_urlsafe(48))
            az("keyvault", "secret", "set", "--vault-name", vault, "--name", SIGNING_KEY,
               "--file", str(path), "--output", "none")  # fmt: skip


# The Investigation Service verifies completed work after this window: an hour unless set.
VERIFICATION_WINDOW = "WINDOPS_VERIFICATION_WINDOW_MINUTES"
STAGING_WINDOW_MINUTES = "2"


def settings_data(outputs: dict[str, Any], tag: str) -> dict[str, str]:
    """windops-settings on Azure: the shared defaults, with Azure's own values over them."""
    data = settings.cluster_settings()
    public = f"https://{outputs['gatewayFqdn']}"
    environment = settings.load().get("AZURE_ENVIRONMENT") or "staging"
    if environment == "staging":
        # The test stage: its full flow waits out the window after the work, as locally.
        data.setdefault(VERIFICATION_WINDOW, STAGING_WINDOW_MINUTES)
    data |= {
        "WINDOPS_ENVIRONMENT": environment,
        "WINDOPS_VERSION": tag,
        # Entra sign-in and Service Bus follow from the environment (ADR 0006).
        "WINDOPS_DATABASE_AUTH": "auto",
        "WINDOPS_EVENTS_BACKEND": "auto",
        "WINDOPS_SERVICEBUS_NAMESPACE": outputs["serviceBusNamespace"],
        "WINDOPS_PUBLIC_URL": public,
        "WINDOPS_ALLOWED_ORIGINS": public,
    }
    return data


def settings_maps(outputs: dict[str, Any], tag: str) -> list[dict[str, Any]]:
    data = settings_data(outputs, tag)
    return [
        {
            "apiVersion": "v1",
            "kind": "ConfigMap",
            "metadata": {
                "name": "windops-settings",
                "namespace": namespace,
                "labels": {"app.kubernetes.io/part-of": "windops"},
            },
            "data": data,
        }
        for namespace in SETTINGS_NAMESPACES
    ]


def ca_secret(pem: str) -> dict[str, Any]:
    """The internal CA, kept in Key Vault, as the Secret cert-manager's CA issuer reads."""
    blocks = re.findall(r"-----BEGIN [A-Z ]+-----.+?-----END [A-Z ]+-----\n?", pem, re.DOTALL)
    certificate = next(block for block in blocks if "CERTIFICATE" in block)
    key = next(block for block in blocks if "PRIVATE KEY" in block)
    return {
        "apiVersion": "v1",
        "kind": "Secret",
        "type": "kubernetes.io/tls",
        "metadata": {"name": CA_SECRET, "namespace": "cert-manager"},
        "stringData": {"tls.crt": certificate, "tls.key": key, "ca.crt": certificate},
    }


def issuer_documents() -> list[dict[str, Any]]:
    """The local PKI without its self-signed CA: on Azure the CA comes from Key Vault, so App
    Gateway can trust it and it outlives the cluster."""
    documents = rendered(SECURITY / "pki")
    return [
        document
        for document in documents
        if not (document["kind"] == "ClusterIssuer" and "selfSigned" in document["spec"])
        and not (document["kind"] == "Certificate" and document["spec"].get("isCA"))
    ]


def install_cert_manager(context: str, vault: str) -> None:
    kubectl(context, "apply", "--server-side", "--force-conflicts",
            "--kustomize", str(SECURITY / "cert-manager"))  # fmt: skip
    for workload in ("cert-manager", "cert-manager-webhook", "cert-manager-cainjector"):
        kubectl(context, "rollout", "status", f"deployment/{workload}",
                "--namespace=cert-manager", "--timeout=300s")  # fmt: skip
    pem = az("keyvault", "secret", "show", "--vault-name", vault, "--name", CA_SECRET,
             "--query", "value", "--output", "tsv")  # fmt: skip
    apply(context, [ca_secret(pem)])
    # cert-manager's webhook refuses requests for a while after it reports ready.
    for attempt in range(30):
        try:
            apply(context, issuer_documents())
            return
        except AzureError:
            if attempt == 29:
                raise
            time.sleep(5)


def monitoring_documents(outputs: dict[str, Any]) -> list[dict[str, Any]]:
    """The Collector for Application Insights, and managed Prometheus's scrape job."""
    documents = substitute(rendered(MONITORING), placeholder_values(outputs))
    for document in documents:
        document["metadata"].setdefault("namespace", OBSERVABILITY)
    return list(documents)


def postgres_documents(outputs: dict[str, Any], image: str) -> list[dict[str, Any]]:
    """The Job that gives each service its database and Entra login, as the server's admin."""
    principals = principal_ids(outputs)
    roles = [
        f"{principal_name(workload)}={principals[workload]}={database_name(workload)}"
        for workload in DATABASE_WORKLOADS
    ]
    # Keycloak's database and Entra login, which its JDBC plugin signs in as (ADR 0059).
    roles.append(azure_keycloak.database_role(principals[azure_keycloak.NAME]))
    command = [
        "python", "-m", "windops_migrations", "provision-entra",
        "--host", outputs["postgresHost"], "--admin", f"id-{POSTGRES_ADMIN}",
        *[item for role in roles for item in ("--role", role)],
    ]  # fmt: skip
    labels = {"app.kubernetes.io/name": "windops-postgres-provision",
              "app.kubernetes.io/part-of": "windops"}  # fmt: skip
    account = {
        "apiVersion": "v1",
        "kind": "ServiceAccount",
        "metadata": {
            "name": POSTGRES_ADMIN,
            "namespace": DATA,
            "annotations": {"azure.workload.identity/client-id": outputs["postgresAdminClientId"]},
        },
    }
    job = {
        "apiVersion": "batch/v1",
        "kind": "Job",
        "metadata": {"name": "windops-postgres-provision", "namespace": DATA, "labels": labels},
        "spec": {
            "backoffLimit": 0,
            "activeDeadlineSeconds": 600,
            "template": {
                "metadata": {"labels": {**labels, "azure.workload.identity/use": "true"}},
                "spec": {
                    "serviceAccountName": POSTGRES_ADMIN,
                    "restartPolicy": "Never",
                    "securityContext": RUN_AS_SERVICE,
                    "containers": [
                        {
                            "name": "provision",
                            "image": image,
                            "command": command,
                            "resources": {
                                "requests": {"cpu": "50m", "memory": "96Mi"},
                                "limits": {"cpu": "500m", "memory": "256Mi"},
                            },
                            "securityContext": {
                                "allowPrivilegeEscalation": False,
                                "readOnlyRootFilesystem": True,
                                "capabilities": {"drop": ["ALL"]},
                            },
                            "volumeMounts": [{"name": "tmp", "mountPath": "/tmp"}],  # noqa: S108
                        }
                    ],
                    "volumes": [{"name": "tmp", "emptyDir": {"sizeLimit": "16Mi"}}],
                },
            },
        },
    }
    return [account, job]


def migration_job(path: Path, image: str, workload: str) -> dict[str, Any]:
    """A service's migration Job, signed in to PostgreSQL as the service, through Workload ID."""
    job: dict[str, Any] = yaml.safe_load(path.read_text())
    template = job["spec"]["template"]
    template["metadata"].setdefault("labels", {})["azure.workload.identity/use"] = "true"
    spec = template["spec"]
    spec["serviceAccountName"] = workload
    container = spec["containers"][0]
    container["image"] = image
    container["env"] = [
        item for item in container["env"] if item["name"] != "WINDOPS_DATABASE_PASSWORD"
    ] + [{"name": "WINDOPS_DATABASE_AUTH", "value": "entra"}]
    # Mounting the service's SecretProviderClass is what syncs its database Secret from Key Vault.
    container["volumeMounts"].append(
        {"name": "secrets-store", "mountPath": "/mnt/secrets-store", "readOnly": True}
    )
    spec["volumes"].append(
        {
            "name": "secrets-store",
            "csi": {
                "driver": CSI_DRIVER,
                "readOnly": True,
                "volumeAttributes": {"secretProviderClass": workload},
            },
        }
    )
    return job


def pods_not_ready(context: str, namespace: str, name: str) -> str:
    """A Deployment's pods, their phase and restarts: what to look at in `make azure-logs`."""
    try:
        return kubectl(
            context, "get", "pods", f"--namespace={namespace}",
            f"--selector=app.kubernetes.io/name={name}", "--output=wide",
        )  # fmt: skip
    except AzureError as error:
        return f"Its pods could not be listed: {error}"


def chosen(document: dict[str, Any], workloads: Sequence[str] = WORKLOADS) -> bool:
    metadata = document["metadata"]
    name = (metadata.get("labels") or {}).get("app.kubernetes.io/name") or metadata["name"]
    return document["kind"] == "Namespace" or name in workloads


def service_documents(
    outputs: dict[str, Any], registry: str, tag: str, workloads: Sequence[str] = WORKLOADS
) -> list[dict[str, Any]]:
    """The azure overlay's documents for the chosen services, filled in, with their images."""
    documents = [d for d in rendered(OVERLAY) if chosen(d, workloads)]
    documents = substitute(documents, placeholder_values(outputs))
    for document in documents:
        if document["kind"] == "Deployment":
            name = document["metadata"]["name"]
            for container in document["spec"]["template"]["spec"]["containers"]:
                if container["image"].startswith(LOCAL_REGISTRY):
                    container["image"] = image_reference(registry, name, tag)
    return [drain_before_stop(azure_gateway.internal_load_balancer(d)) for d in documents]


# How long a stopping pod goes on answering, once it is out of its Service's endpoints, before it is
# told to stop. Without it, calls still routed to it fail while a release rolls (ADR 0067). Longer
# than the gateway keeps an upstream's address, with room to spare.
DRAIN_SECONDS = 10


def drain_before_stop(document: dict[str, Any]) -> dict[str, Any]:
    """Each container of a Deployment pauses before it stops, so a rolling release drops no call."""
    if document["kind"] == "Deployment":
        for container in document["spec"]["template"]["spec"]["containers"]:
            container.setdefault("lifecycle", {}).setdefault(
                "preStop", {"sleep": {"seconds": DRAIN_SECONDS}}
            )
    return document


DATABASE_WORKLOADS = tuple(workload for workload in BUILT if has_database(workload))


# ---------------------------------------------------------------------------------------- command


def deploy_platform(config: dict[str, Any], outputs: dict[str, Any], context: str) -> int:
    registry, vault, tag = outputs["registryName"], outputs["keyVaultName"], image_tag()
    start_postgres(config)
    push_images(registry, tag, vault)
    azure_keycloak.push_image(registry, tag, vault)
    services = service_documents(outputs, registry, tag)
    print("Writing the services' settings to Key Vault")
    write_vault(vault, services, outputs)
    azure_services.write_cache_logins(vault, needed_secrets(services))
    azure_gateway.ensure_admin_key(vault)
    apply(context, [d for d in services if d["kind"] == "Namespace"])
    # Before anything runs in them, so every step below runs as it will be used.
    print("Applying the network policies: default-deny, then only the calls each workload makes")
    apply(context, rendered(NETWORK))
    # Before any workload of ours, so each must run an image signed by the key (ADR 0066).
    print("Installing the policy controller: only signed images run in the windops namespaces")
    azure_signing.install(
        vault, registry, outputs["imagePolicyClientId"],
        lambda *arguments: kubectl(context, *arguments),
        lambda documents: apply(context, documents, server_side=True), rendered,
    )  # fmt: skip
    apply(context, settings_maps(outputs, tag))
    print("Installing cert-manager, with the internal CA from Key Vault")
    install_cert_manager(context, vault)
    print("Deploying the Collector for Application Insights")
    apply(context, monitoring_documents(outputs))
    print("Deploying Redis, Qdrant and the gateway's etcd, with their credentials from Key Vault")
    azure_stores.deploy_stores(
        vault,
        lambda *arguments: kubectl(context, *arguments),
        lambda documents: apply(context, documents),
        rendered,
    )
    # The service accounts and SecretProviderClasses first: the Jobs sign in with them.
    apply(context, [d for d in services if d["kind"] in ("ServiceAccount", "SecretProviderClass")])
    print("Giving each service its database and Entra login")
    provisioner = image_reference(registry, DATABASE_WORKLOADS[0], tag)
    account, job = postgres_documents(outputs, provisioner)
    apply(context, [account])
    try:
        run_migrations.run_job(yaml.safe_dump(job), context=context)
    except run_migrations.MigrationError as error:
        raise AzureError(str(error)) from error
    print("Deploying Keycloak, signed in to PostgreSQL by its Entra identity")
    azure_keycloak.deploy_keycloak(
        vault,
        azure_keycloak.keycloak_documents(
            outputs, registry, tag, rendered, client_ids(outputs)[azure_keycloak.NAME]
        ),
        lambda *arguments: kubectl(context, *arguments),
        lambda documents: apply(context, documents),
    )
    print("Seeding Keycloak's realm: tenants, clients and demo users")
    azure_services.seed_realm(vault, context, f"https://{outputs['gatewayFqdn']}")
    azure_services.write_mounted_secrets(vault, lambda documents: apply(context, documents))
    # After the seed: a Job mounts its service's whole SecretProviderClass, and the Identity
    # Service's names the client secrets the seed writes. A missing one fails the mount.
    migrate(context, registry, tag)
    print(f"Deploying {len(WORKLOADS)} services")
    apply(context, services)
    for name, namespace in workload_namespaces(services).items():
        if name in AFTER_THE_SEED:
            continue
        # Many start at once, and the cluster adds its second user node for them.
        try:
            kubectl(context, "rollout", "status", f"deployment/{name}",
                    f"--namespace={namespace}", "--timeout=600s")  # fmt: skip
        except AzureError as error:
            raise AzureError(f"{name} did not become available: {error}\n"
                             f"{pods_not_ready(context, namespace, name)}") from error  # fmt: skip
    print("Loading the gateway's routes, plugin settings and certificate into its etcd")
    azure_gateway.load_routes(vault, context, f"https://{outputs['gatewayFqdn']}")
    kubectl(context, "rollout", "status", "deployment/windops-otel-collector",
            f"--namespace={OBSERVABILITY}", "--timeout=300s")  # fmt: skip
    print(f"Deployed {len(WORKLOADS)} services, release {tag}")
    return 0


def migrate(context: str, registry: str, tag: str) -> None:
    """Each service's migrations, signed in as the service, before its release rolls."""
    print("Running each service's migrations, signed in as the service")
    try:
        for workload in DATABASE_WORKLOADS:
            path = source(workload) / "deploy"
            manifest = migration_job(
                path / "migrate-job.yaml", image_reference(registry, workload, tag), workload
            )
            run_migrations.run_job(yaml.safe_dump(manifest), context=context)
    except run_migrations.MigrationError as error:
        raise AzureError(str(error)) from error


def seed_demo_secret(vault: str, name: str) -> str:
    return az("keyvault", "secret", "show", "--vault-name", vault, "--name", name,
              "--query", "value", "--output", "tsv")  # fmt: skip


def seed_secrets(vault: str) -> dict[str, str]:
    """What the seed reads locally from `make secrets`' files and the cluster's Secrets: Keycloak's
    admin password, to find the demo users, and the internal signing key, to call services as an
    administrator. Passed in the seed's environment, never on a command line."""
    # Here, not at the top: they bring in the services' clients, which no other stage needs.
    from scripts.checks.fleet import asset as asset_check
    from scripts.setup import identity_seed

    return {
        identity_seed.ADMIN_PASSWORD_VARIABLE:
            seed_demo_secret(vault, azure_keycloak.ADMIN_PASSWORD),
        asset_check.SIGNING_KEY_VARIABLE: seed_demo_secret(vault, SIGNING_KEY),
    }  # fmt: skip


def seed_demo(outputs: dict[str, Any], context: str) -> int:
    """The demo seed, run against AKS as `make seed-demo` runs locally: in a process whose settings
    name the cluster and the public address. Then the simulator, which its devices start."""
    public = f"https://{outputs['gatewayFqdn']}"
    environment = {
        **os.environ,
        "WINDOPS_KUBE_CONTEXT": context,
        "WINDOPS_PUBLIC_URL": public,
        "WINDOPS_ALLOWED_ORIGINS": public,
        # Locally they are in files and Secrets; here only in Key Vault (ADR 0063).
        **seed_secrets(outputs["keyVaultName"]),
    }
    print("Seeding the demo: roles, tenants, assets, devices, documents and a case in each tenant")
    result = subprocess.run(
        [sys.executable, "-m", "scripts.setup.demo_seed"],
        cwd=REPOSITORY, env=environment, check=False,
    )  # fmt: skip
    if result.returncode != 0:
        raise AzureError("The demo seed failed: its output says why")
    for name in sorted(AFTER_THE_SEED):
        # Restarted, so it reads the devices now rather than when the kubelet next syncs.
        kubectl(context, "rollout", "restart", f"deployment/{name}", f"--namespace={APPLICATION}")
        try:
            kubectl(context, "rollout", "status", f"deployment/{name}",
                    f"--namespace={APPLICATION}", "--timeout=600s")  # fmt: skip
        except AzureError as error:
            pods = pods_not_ready(context, APPLICATION, name)
            raise AzureError(f"{name} did not become available: {error}\n{pods}") from error
    print("The demo is seeded, and the simulator streams its fleet through the gateway")
    return 0


# The checks that run on Azure as locally, through the WAF (ADR 0065), by their modules.
CHECKS = {
    "smoke": "scripts.checks.smoke",
    "flow": "scripts.checks.fleet.full_flow",
    "release": "scripts.checks.release",
}
PROMETHEUS_RESOURCE = "https://prometheus.monitor.azure.com"


def prometheus_query_url(config: dict[str, Any], outputs: dict[str, Any]) -> str:
    return az("resource", "show", "--subscription", config["subscription"],
              "--resource-group", outputs["dataResourceGroup"],
              "--name", f"amw-windops-{config['environment']}",
              "--resource-type", "Microsoft.Monitor/accounts",
              "--query", "properties.metrics.prometheusQueryEndpoint",
              "--output", "tsv").strip()  # fmt: skip


def check_environment(
    config: dict[str, Any], outputs: dict[str, Any], context: str, folder: Path
) -> dict[str, str]:
    """What a check reads locally from the cluster and this machine, for Azure: the public address
    and its certificate, the secrets from Key Vault, and SQL in the services' own pods. Passed in
    the check's environment, never on a command line."""
    from scripts.checks import smoke
    from scripts.lib.database import IN_SERVICE_PODS
    from scripts.setup import azure_realm, identity_seed

    vault, public = outputs["keyVaultName"], f"https://{outputs['gatewayFqdn']}"
    certificate = folder / "public.pem"
    certificate.write_text(azure_gateway.public_certificate(vault))
    token = az("account", "get-access-token", "--resource", PROMETHEUS_RESOURCE,
               "--query", "accessToken", "--output", "tsv").strip()  # fmt: skip
    return {
        **os.environ,
        "WINDOPS_KUBE_CONTEXT": context,
        "WINDOPS_PUBLIC_URL": public,
        "WINDOPS_ALLOWED_ORIGINS": public,
        **seed_secrets(vault),
        identity_seed.DEMO_PASSWORDS_VARIABLE: seed_demo_secret(vault, azure_realm.DEMO_PASSWORDS),
        identity_seed.PUBLIC_CA_VARIABLE: str(certificate),
        IN_SERVICE_PODS: "on",
        smoke.PROMETHEUS_URL: prometheus_query_url(config, outputs),
        smoke.PROMETHEUS_TOKEN: token,
        smoke.AZURE_SUBSCRIPTION: config["subscription"],
    }


def run_check(
    name: str, config: dict[str, Any], outputs: dict[str, Any], context: str,
    arguments: Sequence[str] = (),
) -> int:  # fmt: skip
    """The smoke test, the full flow or the release check, against AKS through the WAF, as
    `make smoke-test` and `make full-flow-check` run locally."""
    with tempfile.TemporaryDirectory() as folder:
        environment = check_environment(config, outputs, context, Path(folder))
        print(f"Running the {name} check through https://{outputs['gatewayFqdn']}", flush=True)
        result = subprocess.run(
            [sys.executable, "-m", CHECKS[name], *arguments],
            cwd=REPOSITORY, env=environment, check=False,
        )  # fmt: skip
    if result.returncode != 0:
        raise AzureError(f"The {name} check failed: its output says why")
    return 0


# ------------------------------------------------------------------------------------------ proof


def check(passed: bool, message: str) -> None:
    if not passed:
        raise AzureError(f"FAIL {message}")
    print(f"PASS {message}")


def workload_namespaces(documents: Iterable[dict[str, Any]]) -> dict[str, str]:
    return {
        d["metadata"]["name"]: d["metadata"]["namespace"]
        for d in documents
        if d["kind"] == "Deployment"
    }


def free_port() -> int:
    import socket

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def echo_through_mutual_tls(context: str, attempts: int = 30) -> dict[str, Any]:
    """The caller answers once it has called the responder over gRPC, with mutual TLS and a signed
    identity, which the responder requires. The caller serves its API on plain HTTP, port 8080, as
    the gateway's route reaches it, so this reaches it the same way, through a port-forward."""
    import socket

    import httpx

    port = free_port()
    process = subprocess.Popen(
        ["kubectl", "--context", context, "port-forward", "--namespace=windops-application",
         "deployment/windops-sample-caller", f"{port}:{CALLER_PORT}"],
        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
    )  # fmt: skip
    last: Any = None
    try:
        # A port-forward takes a moment to listen: wait for it, or for it to stop.
        for _ in range(100):
            if process.poll() is not None:
                reason = process.stderr.read() if process.stderr else ""
                raise AzureError(f"The port-forward to the caller stopped: {reason}")
            with socket.socket() as probe:
                probe.settimeout(0.2)
                if probe.connect_ex(("127.0.0.1", port)) == 0:
                    break
            time.sleep(0.1)
        with httpx.Client(timeout=8) as client:
            for _ in range(attempts):
                try:
                    response = client.get(
                        f"http://127.0.0.1:{port}/sample/echo", params={"message": "hello"}
                    )
                    if response.status_code == 200:
                        body: dict[str, Any] = response.json()
                        return body
                    last = f"{response.status_code} {response.text[:200]}"
                except httpx.HTTPError as error:
                    last = f"{type(error).__name__}: {error}"
                time.sleep(2)
    finally:
        process.terminate()
        process.wait(timeout=10)
    raise AzureError(f"The sample caller never answered: {last}")


def insights_query(app_id: str, query: str) -> int:
    """A count from Application Insights, signed in as the Azure CLI's identity."""
    found = az_json(
        "rest", "--method", "get",
        "--url", f"https://api.applicationinsights.io/v1/apps/{app_id}/query",
        "--url-parameters", f"query={query}",
        "--resource", "https://api.applicationinsights.io",
    )  # fmt: skip
    return int(found["tables"][0]["rows"][0][0])


def traces_arrive(outputs: dict[str, Any], minutes: int = 10) -> int:
    """Wait for the echo's request in Application Insights: ingestion takes a few minutes."""
    app_id = az("resource", "show", "--resource-group", outputs["dataResourceGroup"],
                "--name", outputs["applicationInsightsName"],
                "--resource-type", "Microsoft.Insights/components",
                "--query", "properties.AppId", "--output", "tsv")  # fmt: skip
    query = "requests | where timestamp > ago(1h) | where name has '/sample/echo' | count"
    deadline = time.monotonic() + minutes * 60
    while True:
        count = insights_query(app_id, query)
        if count or time.monotonic() > deadline:
            return count
        time.sleep(20)


def prove_realm(context: str, issuer: str, ca: str) -> None:
    """The realm is seeded, and names the public address its tokens will carry."""
    port = free_port()
    forward = subprocess.Popen(
        ["kubectl", "--context", context, "port-forward", "--namespace=windops-system",
         "service/windops-keycloak", f"{port}:8443"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )  # fmt: skip
    try:
        announced = ""
        for _ in range(30):
            try:
                announced = azure_services.realm_issuer(ca, port)
                break
            except Exception:  # Until the port-forward is up.
                time.sleep(2)
        check(announced == issuer, f"The windops realm is seeded, its issuer {announced}")
    finally:
        forward.terminate()


# Connects, or says why not, from inside a pod: the network policy is what decides.
CONNECT = """
import socket, sys
try:
    socket.create_connection((sys.argv[1], int(sys.argv[2])), timeout=8).close()
    print("connected")
except OSError as error:
    print(type(error).__name__)
"""


def reaches(context: str, namespace: str, deployment: str, host: str, port: int) -> bool:
    answer = kubectl(context, "exec", f"deployment/{deployment}", f"--namespace={namespace}",
                     "--", "python", "-c", CONNECT, host, str(port))  # fmt: skip
    return answer.strip() == "connected"


def prove_network(context: str) -> None:
    """Default-deny holds, a named endpoint is reachable only by its workload, and nothing else."""
    from scripts.generate.network_policies import NAMESPACES

    for namespace in NAMESPACES:
        kubectl(context, "get", "networkpolicy", "windops-default-deny", f"--namespace={namespace}")
    check(True, f"Every namespace denies by default ({len(NAMESPACES)} namespaces)")
    application = "windops-application"
    check(
        reaches(context, application, "windops-agent-runtime", "api.anthropic.com", 443),
        "The Agent Runtime reaches the Claude API, its named endpoint, by DNS name",
    )
    check(
        not reaches(context, application, "windops-sample-caller", "api.anthropic.com", 443),
        "The sample caller, which names no endpoint, cannot reach the Claude API",
    )
    check(
        not reaches(
            context,
            application,
            "windops-sample-caller",
            "windops-redis.windops-data.svc.cluster.local",
            6379,
        ),
        "The sample caller, which uses no cache, cannot reach Redis",
    )


def prove_platform(outputs: dict[str, Any], context: str, config: dict[str, Any]) -> None:
    """The services run on Azure with no stored password, and their telemetry reaches Azure."""
    registry, tag = outputs["registryName"], image_tag()
    namespaces = workload_namespaces(service_documents(outputs, registry, tag))
    for name, namespace in namespaces.items():
        kubectl(context, "wait", f"deployment/{name}", f"--namespace={namespace}",
                "--for=condition=Available", "--timeout=180s")  # fmt: skip
    check(True, f"{len(namespaces)} services are Available, with their Secrets from Key Vault")
    for workload in DATABASE_WORKLOADS:
        state = run_migrations.job_state(f"{workload}-migrate", namespaces[workload], context)
        check(state == "Complete", f"{workload}'s migrations ran, signed in to PostgreSQL by Entra")
    pods = json.loads(kubectl(context, "get", "pods", "--all-namespaces",
                              "--selector=azure.workload.identity/use=true",
                              "--output=json"))["items"]  # fmt: skip
    passwords = [
        f"{pod['metadata']['name']}: {item['name']}"
        for pod in pods
        for container in pod["spec"]["containers"]
        for item in container.get("env") or []
        if item["name"] in ("WINDOPS_DATABASE_PASSWORD", "WINDOPS_EVENTS_PASSWORD")
    ]
    check(not passwords, f"No Workload ID pod is given a password ({len(pods)} pods)")
    body = echo_through_mutual_tls(context)
    check(
        body == {"message": "hello", "tenant_id": "sample"},
        "The caller reached the responder over mutual TLS with a signed identity",
    )
    count = traces_arrive(outputs)
    check(count > 0, f"Application Insights has the echo's trace ({count} requests)")
    azure_stores.prove_stores(
        outputs["keyVaultName"], context, lambda *arguments: kubectl(context, *arguments), check,
        free_port(),
    )  # fmt: skip
    ca = azure_stores.internal_ca(outputs["keyVaultName"])
    azure_keycloak.prove_keycloak(
        outputs["keyVaultName"], context, lambda *arguments: kubectl(context, *arguments), check,
        free_port(), ca,
    )  # fmt: skip
    prove_realm(context, f"https://{outputs['gatewayFqdn']}/auth/realms/windops", ca)
    prove_network(context)
    azure_signing.prove(
        registry, image_reference(registry, DATABASE_WORKLOADS[0], tag),
        lambda *arguments: kubectl(context, *arguments), check,
    )  # fmt: skip
    azure_gateway.prove_edge(config, outputs, check)
