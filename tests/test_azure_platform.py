"""The services' deployment onto AKS, checked without Azure (scripts/setup/azure_platform.py)."""

import io
import json
import re
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts.lib import settings
from scripts.setup import azure_deploy, azure_gateway, azure_platform, azure_services, azure_stores
from scripts.setup.azure_platform import (
    BUILT,
    DATABASE_WORKLOADS,
    LATER,
    OVERLAY,
    OWN_CONTEXT,
    SIGNING_KEY,
    USED_AS_IS,
    WORKLOADS,
    ca_secret,
    image_reference,
    issuer_documents,
    migration_job,
    monitoring_documents,
    needed_secrets,
    postgres_documents,
    provided_elsewhere,
    rendered,
    service_documents,
    settings_data,
    source,
    vault_values,
)

ROOT = Path(__file__).resolve().parents[1]
WORKLOADS_JSON = ROOT / "infrastructure" / "azure" / "bicep" / "generated" / "workloads.json"
PIPELINES = ROOT / "infrastructure" / "azure" / "pipelines"
TAG = "0123456789ab"
# No Azure identity: the console reads no secret and calls nothing, and the simulator only sends
# to the gateway, with device tokens the demo seed gives it.
NO_IDENTITY = frozenset({"windops-frontend", "windops-simulator"})


def fake_id(index: int, kind: int) -> str:
    return f"{kind:08x}-0000-4000-8000-{index:012x}"


@pytest.fixture(scope="module")
def outputs() -> dict[str, Any]:
    workloads = json.loads(WORKLOADS_JSON.read_text())
    return {
        "keyVaultName": "kv-windops-staging-abc123",
        "registryName": "crwindopsstagingabc123",
        "tenantId": fake_id(0, 9),
        "postgresHost": "psql-windops-staging-abc123.postgres.database.azure.com",
        "postgresAdminClientId": fake_id(0, 7),
        "serviceBusNamespace": "sb-windops-staging-abc123.servicebus.windows.net",
        "gatewayFqdn": "windops-staging-abc123.swedencentral.cloudapp.azure.com",
        "dataResourceGroup": "rg-windops-staging-data",
        "applicationInsightsName": "appi-windops-staging",
        "workloadClientIds": [
            {"name": w["name"], "clientId": fake_id(i, 1), "principalId": fake_id(i, 2)}
            for i, w in enumerate(workloads)
        ],
    }


@pytest.fixture(scope="module")
def services(outputs: dict[str, Any]) -> list[dict[str, Any]]:
    return service_documents(outputs, outputs["registryName"], TAG)


def deployments(documents: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {d["metadata"]["name"]: d for d in documents if d["kind"] == "Deployment"}


def test_it_deploys_every_workload_of_the_overlay_the_simulator_included(
    services: Any, outputs: dict[str, Any]
) -> None:
    """Steps 3 to 5: every workload of the azure overlay (ADR 0063)."""
    assert set(deployments(services)) == set(WORKLOADS)
    overlay = {d["metadata"]["name"] for d in rendered(OVERLAY) if d["kind"] == "Deployment"}
    assert set(WORKLOADS) == overlay and not LATER
    simulator = deployments(services)["windops-simulator"]["spec"]["template"]["spec"]
    assert simulator["containers"][0]["image"] == image_reference(
        outputs["registryName"], "windops-simulator", TAG
    )
    # Built from the repository's root, as `make images` builds it.
    assert source("windops-simulator") == ROOT / "simulator"
    assert "windops-simulator" not in OWN_CONTEXT and "windops-simulator" in BUILT
    assert "windops-simulator" not in DATABASE_WORKLOADS
    assert {"windops-gateway", "windops-frontend"} <= set(WORKLOADS)
    # We build all but the gateway, which runs APISIX's own image.
    assert set(BUILT) == set(WORKLOADS) - USED_AS_IS == set(WORKLOADS) - {"windops-gateway"}
    # Each one with a database has its migrations, and is built from its own directory.
    for workload in BUILT:
        assert (source(workload) / "Dockerfile").is_file(), workload
    assert set(DATABASE_WORKLOADS) == {
        w for w in BUILT
        if f"name: {w}-database" in (source(w) / "deploy" / "deployment.yaml").read_text()
    }  # fmt: skip
    assert {"windops-asset", "windops-telemetry", "windops-agent-runtime"} <= set(
        DATABASE_WORKLOADS
    )
    for workload in DATABASE_WORKLOADS:
        assert (source(workload) / "deploy" / "migrate-job.yaml").is_file(), workload
    # Each one has its service account for Workload ID, and its SecretProviderClass, but those
    # that use no Azure service.
    for kind in ("ServiceAccount", "SecretProviderClass"):
        names = {d["metadata"]["name"] for d in services if d["kind"] == kind}
        assert names == set(WORKLOADS) - NO_IDENTITY, kind


def test_mcp_servers_are_built_from_their_own_directories() -> None:
    assert source("windops-mcp-tavily") == ROOT / "mcp-servers" / "tavily-mcp"
    assert source("windops-agent-sandbox-adapter") == ROOT / "services" / "agent-sandbox-adapter"
    assert source("windops-asset") == ROOT / "services" / "asset-service"


def test_every_placeholder_is_filled_and_images_come_from_the_registry(
    services: Any, outputs: dict[str, Any]
) -> None:
    text = json.dumps(services)
    assert "${AZURE_" not in text
    for name, deployment in deployments(services).items():
        spec = deployment["spec"]["template"]["spec"]
        if name not in NO_IDENTITY:
            assert spec["serviceAccountName"] == name
            labels = deployment["spec"]["template"]["metadata"]["labels"]
            assert labels["azure.workload.identity/use"] == "true"
        for container in spec["containers"]:
            if name in USED_AS_IS:
                assert container["image"].startswith("apache/apisix:")
                assert "@sha256:" in container["image"]
            else:
                assert container["image"] == f"{outputs['registryName']}.azurecr.io/{name}:{TAG}"
            names = {item["name"] for item in container.get("env") or []}
            assert not names & {"WINDOPS_DATABASE_PASSWORD", "WINDOPS_EVENTS_PASSWORD"}


def test_key_vault_holds_every_secret_the_services_read_and_no_password(
    services: Any, outputs: dict[str, Any]
) -> None:
    values = vault_values(outputs)
    elsewhere = {name for name in needed_secrets(services) if provided_elsewhere(name)}
    assert needed_secrets(services) == set(values) | {SIGNING_KEY} | elsewhere
    # The caches' logins, the Identity Service's client and the gateway's admin key come from
    # their own steps.
    caches = set(azure_services.cache_values(json.loads(azure_stores.new_redis_passwords())))
    assert {n for n in elsewhere if "-cache--" in n} <= caches
    others = {n for n in elsewhere if "-cache--" not in n}
    assert others == azure_services.SEEDED | {azure_gateway.ADMIN_KEY}
    assert values["windops-audit-database--username"] == "id-windops-audit"
    assert values["windops-audit-database--database"] == "windops_audit"
    assert values["windops-audit-database--host"] == outputs["postgresHost"]
    assert not any("password" in name or "secret" in name for name in values)


def test_the_database_job_runs_as_postgres_entra_administrator(outputs: dict[str, Any]) -> None:
    account, job = postgres_documents(outputs, "registry/windops-asset:tag")
    assert account["metadata"] == {
        "name": "windops-postgres-admin",
        "namespace": "windops-data",
        "annotations": {"azure.workload.identity/client-id": outputs["postgresAdminClientId"]},
    }
    template = job["spec"]["template"]
    assert template["metadata"]["labels"]["azure.workload.identity/use"] == "true"
    assert template["spec"]["serviceAccountName"] == "windops-postgres-admin"
    command = template["spec"]["containers"][0]["command"]
    assert command[:4] == ["python", "-m", "windops_migrations", "provision-entra"]
    assert command[command.index("--admin") + 1] == "id-windops-postgres-admin"
    roles = [command[i + 1] for i, item in enumerate(command) if item == "--role"]
    principals = {item["name"]: item["principalId"] for item in outputs["workloadClientIds"]}
    services = [f"id-{w}={principals[w]}={w.replace('-', '_')}" for w in DATABASE_WORKLOADS]
    # And Keycloak's (ADR 0059).
    keycloak = f"id-windops-keycloak={principals['windops-keycloak']}=windops_keycloak"
    assert roles == [*services, keycloak]
    assert "env" not in template["spec"]["containers"][0]  # no password, a token


def test_migrations_sign_in_as_the_service_through_workload_id() -> None:
    path = ROOT / "services" / "audit-service" / "deploy" / "migrate-job.yaml"
    job = migration_job(path, "registry/windops-audit:tag", "windops-audit")
    template = job["spec"]["template"]
    assert template["metadata"]["labels"]["azure.workload.identity/use"] == "true"
    assert template["spec"]["serviceAccountName"] == "windops-audit"
    container = template["spec"]["containers"][0]
    assert container["image"] == "registry/windops-audit:tag"
    env = {item["name"]: item for item in container["env"]}
    assert "WINDOPS_DATABASE_PASSWORD" not in env
    assert env["WINDOPS_DATABASE_AUTH"] == {"name": "WINDOPS_DATABASE_AUTH", "value": "entra"}
    volumes = {v["name"]: v for v in template["spec"]["volumes"]}
    assert volumes["secrets-store"]["csi"]["volumeAttributes"] == {
        "secretProviderClass": "windops-audit"
    }


def test_cert_manager_issues_from_the_ca_kept_in_key_vault() -> None:
    documents = issuer_documents()
    kinds = [(d["kind"], d["metadata"]["name"]) for d in documents]
    assert ("ClusterIssuer", "windops-internal") in kinds
    assert ("ClusterIssuer", "windops-selfsigned") not in kinds
    assert not any(d["kind"] == "Certificate" and d["spec"].get("isCA") for d in documents)
    assert sum(1 for kind, name in kinds if name == "windops-trust") == 3

    pem = azure_deploy.make_ca("staging")
    secret = ca_secret(pem)
    assert secret["type"] == "kubernetes.io/tls"
    assert secret["metadata"] == {"name": "windops-internal-ca", "namespace": "cert-manager"}
    data = secret["stringData"]
    assert "PRIVATE KEY" in data["tls.key"] and "PRIVATE KEY" not in data["tls.crt"]
    assert data["ca.crt"] == data["tls.crt"]


def test_the_cluster_settings_point_at_azure_and_hold_no_secret(outputs: dict[str, Any]) -> None:
    data = settings_data(outputs, TAG)
    assert data["WINDOPS_ENVIRONMENT"] == "staging"
    assert data["WINDOPS_VERSION"] == TAG
    assert data["WINDOPS_SERVICEBUS_NAMESPACE"] == outputs["serviceBusNamespace"]
    assert data["WINDOPS_PUBLIC_URL"] == f"https://{outputs['gatewayFqdn']}"
    assert data["WINDOPS_DATABASE_AUTH"] == data["WINDOPS_EVENTS_BACKEND"] == "auto"
    assert not any(re.search(r"(PASSWORD|SECRET|KEY)$", name) for name in data)
    assert not any(name.startswith("AZURE_") for name in data)


def test_staging_verifies_completed_work_within_the_flow_checks_wait(
    outputs: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The pipeline has no .env, and the service's default window is an hour: the full flow waits
    ten minutes for the verification."""
    real = settings.load
    without = {k: v for k, v in real().items() if k != "WINDOPS_VERIFICATION_WINDOW_MINUTES"}
    monkeypatch.setattr(settings, "load", lambda: without)
    assert settings_data(outputs, TAG)["WINDOPS_VERIFICATION_WINDOW_MINUTES"] == "2"
    monkeypatch.setattr(settings, "load", lambda: {**without, "AZURE_ENVIRONMENT": "production"})
    assert "WINDOPS_VERIFICATION_WINDOW_MINUTES" not in settings_data(outputs, TAG)


def test_the_collector_is_filled_in_for_application_insights(outputs: dict[str, Any]) -> None:
    documents = monitoring_documents(outputs)
    assert "${AZURE_" not in json.dumps(documents)  # ${env:...} is the Collector's own
    namespaces = {(d["kind"], d["metadata"]["namespace"]) for d in documents}
    assert ("Deployment", "windops-observability") in namespaces
    assert ("ConfigMap", "kube-system") in namespaces  # managed Prometheus's scrape job


def test_the_pipeline_deploys_the_platform_then_seeds_the_demo_before_prove() -> None:
    text = (PIPELINES / "azure-pipelines.yml").read_text()
    order = [
        text.index(f"- stage: {name}")
        for name in ("Validate", "Deploy", "Platform", "Demo", "Prove", "RemoveCompute")
    ]
    assert order == sorted(order)
    assert "azure_deploy platform" in text and "azure_deploy demo" in text
    # The compute goes whichever of them failed.
    assert "dependsOn: [Deploy, Platform, Demo, Prove, Flow, Release]" in text
    assert "tests/test_azure_platform.py" in text


def test_postgresql_is_stopped_every_night_unless_a_cluster_uses_it() -> None:
    pipeline = yaml.safe_load((PIPELINES / "azure-postgres-stop.yml").read_text())
    assert pipeline["trigger"] == "none" and pipeline["pr"] == "none"
    assert pipeline["schedules"][0]["always"] is True
    assert "azure_deploy stop-postgres" in json.dumps(pipeline["steps"])


class FakeAz:
    def __init__(self, answers: dict[str, str]) -> None:
        self.answers, self.calls = answers, list[str]()

    def __call__(self, *arguments: str, capture: bool = True) -> str:
        command = " ".join(arguments[:5])
        self.calls.append(command)
        return next((v for k, v in self.answers.items() if command.startswith(k)), "")


def test_postgresql_is_left_running_while_the_compute_exists(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = FakeAz({"group exists --name rg-windops-staging": "true"})
    monkeypatch.setattr(azure_deploy, "az", fake)
    monkeypatch.setattr(azure_deploy, "az_json", lambda *_: pytest.fail("listed servers"))
    assert azure_deploy.stop_postgres({"environment": "staging", "subscription": "s"}) == 0
    assert not any("stop" in call for call in fake.calls)


def test_postgresql_is_stopped_when_no_cluster_uses_it(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeAz({"group exists --name rg-windops-staging-data": "true"})
    monkeypatch.setattr(azure_deploy, "az", fake)
    monkeypatch.setattr(azure_deploy, "az_json", lambda *_: [{"n": "psql", "s": "Ready"}])
    azure_deploy.stop_postgres({"environment": "staging", "subscription": "s"})
    assert "postgres flexible-server stop --resource-group rg-windops-staging-data" in fake.calls


def test_the_images_are_built_for_the_nodes_platform(monkeypatch: pytest.MonkeyPatch) -> None:
    from scripts.setup import azure_signing

    commands: list[list[str]] = []
    monkeypatch.setattr(azure_platform, "az", lambda *_: "")
    monkeypatch.setattr(azure_signing, "ensure_key", lambda vault: commands.append(["key", vault]))

    def publish(reference: str, vault: str, exceptions: object = None) -> str:
        commands.append(["publish", reference, vault])
        return "sha256:a"

    monkeypatch.setattr(azure_signing, "publish", publish)
    monkeypatch.setattr("subprocess.run", lambda command, **_: commands.append(command))
    azure_platform.push_images("crwindops", TAG, "kv", ["windops-audit"])
    key, build, published, remove = commands
    assert key == ["key", "kv"]
    assert build[:2] == ["docker", "build"] and "linux/amd64" in build
    assert build[build.index("--file") + 1].endswith("services/audit-service/Dockerfile")
    assert published == ["publish", f"crwindops.azurecr.io/windops-audit:{TAG}", "kv"]
    assert remove == ["docker", "image", "rm", f"crwindops.azurecr.io/windops-audit:{TAG}"]


def test_each_pipeline_agent_lets_itself_through_the_firewalls(
    monkeypatch: pytest.MonkeyPatch, outputs: dict[str, Any]
) -> None:
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(azure_deploy, "public_ip", lambda: "203.0.113.7")

    def az(*arguments: str) -> str:
        calls.append(arguments)
        return ""

    monkeypatch.setattr(azure_deploy, "az", az)
    monkeypatch.setattr(azure_deploy, "az_json", lambda *arguments: ["198.51.100.0/24"])
    monkeypatch.setattr("time.sleep", lambda _: None)
    cluster = {**outputs, "computeResourceGroup": "rg-c", "clusterName": "aks"}
    config = {"subscription": "s", "configured_ranges": ["198.51.100.0/24"]}
    azure_deploy.allow_this_machine(config, cluster)
    commands = {" ".join(call[:5]) for call in calls}
    assert "aks update --subscription s --resource-group" in commands
    update = next(call for call in calls if call[:2] == ("aks", "update"))
    # The cluster's ranges are replaced, so the existing ones stay.
    assert update[-1] == "198.51.100.0/24,203.0.113.7/32"
    assert any(call[:3] == ("keyvault", "network-rule", "add") for call in calls)
    assert any(call[:5] == ("servicebus", "namespace", "network-rule-set", "ip-rule", "add")
               for call in calls)  # fmt: skip

    calls.clear()
    monkeypatch.setattr(azure_deploy, "public_ip", lambda: "198.51.100.9")
    azure_deploy.allow_this_machine(config, cluster)
    assert calls == []  # an operator's configured range is already allowed


def test_a_stopped_postgresql_is_started_before_it_is_deployed_to(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = FakeAz({"group exists --name rg-windops-staging-data": "true"})
    monkeypatch.setattr(azure_deploy, "az", fake)
    states = iter(["Stopped", "Ready"])
    monkeypatch.setattr(azure_deploy, "az_json", lambda *_: [{"n": "psql", "s": next(states)}])
    monkeypatch.setattr("time.sleep", lambda _: None)
    azure_deploy.start_postgres({"environment": "staging", "subscription": "s"})
    assert "postgres flexible-server start --resource-group rg-windops-staging-data" in fake.calls
    source = (ROOT / "scripts" / "setup" / "azure_deploy.py").read_text()
    up = source[source.index("def up(") : source.index("def down(")]
    assert up.index("start_postgres(config)") < up.index("deployCompute=False")


def test_a_postgresql_still_stopping_is_waited_for_then_started(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """2026-11-13: a deploy found the server stopping, did not start it, and Azure refused it."""
    fake = FakeAz({"group exists --name rg-windops-staging-data": "true"})
    monkeypatch.setattr(azure_deploy, "az", fake)
    states = iter(["Stopping", "Stopping", "Stopped", "Starting", "Ready"])
    monkeypatch.setattr(azure_deploy, "az_json", lambda *_: [{"n": "psql", "s": next(states)}])
    monkeypatch.setattr("time.sleep", lambda _: None)
    azure_deploy.start_postgres({"environment": "staging", "subscription": "s"})
    starts = [c for c in fake.calls if c.startswith("postgres flexible-server start")]
    assert len(starts) == 1
    with pytest.raises(StopIteration):
        next(states)  # it returned only once the server was Ready


def test_a_ready_postgresql_is_left_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeAz({"group exists --name rg-windops-staging-data": "true"})
    monkeypatch.setattr(azure_deploy, "az", fake)
    monkeypatch.setattr(azure_deploy, "az_json", lambda *_: [{"n": "psql", "s": "Ready"}])
    monkeypatch.setattr("time.sleep", lambda _: pytest.fail("waited"))
    azure_deploy.start_postgres({"environment": "staging", "subscription": "s"})
    assert not any(c.startswith("postgres flexible-server start") for c in fake.calls)


def test_a_postgresql_that_never_becomes_ready_fails_the_deploy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = FakeAz({"group exists --name rg-windops-staging-data": "true"})
    monkeypatch.setattr(azure_deploy, "az", fake)
    monkeypatch.setattr(azure_deploy, "az_json", lambda *_: [{"n": "psql", "s": "Updating"}])
    monkeypatch.setattr("time.sleep", lambda _: None)
    with pytest.raises(azure_deploy.AzureError, match="did not become Ready"):
        azure_deploy.start_postgres({"environment": "staging", "subscription": "s"}, wait_seconds=0)


def test_an_existing_budget_keeps_its_start_date(monkeypatch: pytest.MonkeyPatch) -> None:
    """2026-12-03: a budget made in November failed every deploy in December, as Azure refuses
    to change a budget's start date."""
    calls: list[tuple[str, ...]] = []

    def az(*arguments: str, capture: bool = True) -> str:
        calls.append(arguments)
        if arguments[:3] == ("consumption", "budget", "show"):
            return "2026-11-01T00:00:00Z"
        return '{"properties": {"outputs": {}}}'

    monkeypatch.setattr(azure_deploy, "az", az)
    config = {"subscription": "s", "environment": "staging", "location": "swedencentral",
              "ranges": [], "email": "alerts@example.com", "budget": 100}  # fmt: skip
    azure_deploy.deploy(config, "operator", what_if=False)
    create = next(c for c in calls if c[:3] == ("deployment", "sub", "create"))
    assert "budgetStartDate=2026-11-01" in create


def test_a_new_budget_starts_in_the_current_month(monkeypatch: pytest.MonkeyPatch) -> None:
    def az(*arguments: str, capture: bool = True) -> str:
        if arguments[:3] == ("consumption", "budget", "show"):
            raise azure_deploy.AzureError("ResourceNotFound")
        return ""

    monkeypatch.setattr(azure_deploy, "az", az)
    assert azure_deploy.budget_start({"subscription": "s", "environment": "staging"}) == ""
    # Then the template's own default applies: the first of the current month.
    bicep = (ROOT / "infrastructure" / "azure" / "bicep" / "main.bicep").read_text()
    assert "param budgetStartDate string = '${utcNow('yyyy-MM')}-01'" in bicep


def test_down_removes_grafanas_roles_before_deleting_it(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, ...]] = []

    def az(*arguments: str, capture: bool = True) -> str:
        calls.append(arguments)
        return ""

    def az_json(*arguments: str) -> Any:
        if arguments[:2] == ("resource", "list"):
            return ["grafana-principal"]
        return ["/assignment/one", "/assignment/two"]

    monkeypatch.setattr(azure_deploy, "az", az)
    monkeypatch.setattr(azure_deploy, "az_json", az_json)
    azure_deploy.remove_grafana_access("s", "rg-windops-staging-compute")
    assert calls == [
        ("role", "assignment", "delete", "--subscription", "s", "--ids",
         "/assignment/one", "/assignment/two"),
    ]  # fmt: skip
    source = (ROOT / "scripts" / "setup" / "azure_deploy.py").read_text()
    down = source[source.index("def down(") : source.index("def stop_postgres(")]
    assert down.index("remove_grafana_access(") < down.index('"group", "delete"')


def test_logs_read_the_workloads_from_log_analytics_and_refuse_injection() -> None:
    query = azure_deploy.logs_query("2h", "windops-postgres-provision")
    assert query.startswith("ContainerLogV2 | where TimeGenerated > ago(2h)")
    assert "PodName startswith 'windops-postgres-provision'" in query
    for since, pod in (("2h; drop", ""), ("2h", "x' or 1==1 //"), ("forever", "")):
        with pytest.raises(azure_deploy.AzureError):
            azure_deploy.logs_query(since, pod)


def test_each_image_leaves_the_agent_once_the_registry_has_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A hosted agent's disk holds about 14 GB, and the images alone fill it."""
    from scripts.setup import azure_keycloak, azure_signing

    commands: list[list[str]] = []

    def run(command: list[str], **_: Any) -> None:
        commands.append(command)

    monkeypatch.setattr(subprocess, "run", run)

    def publish(reference: str, vault: str, exceptions: object = None) -> str:
        commands.append(["scan, push and sign", reference, vault])
        return "sha256:a"

    monkeypatch.setattr(azure_signing, "publish", publish)
    azure_platform.build_and_push("acr", TAG, "windops-asset", "kv")
    azure_keycloak.push_image("acr", TAG, "kv")
    for reference in (f"acr.azurecr.io/windops-asset:{TAG}", azure_keycloak.image("acr", TAG)):
        steps = [c[:3] for c in commands if reference in c]
        assert steps == [["docker", "build", "--quiet"], ["scan, push and sign", reference, "kv"],
                         ["docker", "image", "rm"]], reference  # fmt: skip


def test_the_platform_stage_frees_the_agents_disk_before_building() -> None:
    pipeline = yaml.safe_load((PIPELINES / "azure-pipelines.yml").read_text())
    text = json.dumps(pipeline)
    assert "Free the agent's disk" in text
    platform = text[text.index('"stage": "Platform"') :]
    assert platform.index("Free the agent's disk") < platform.index("azure_deploy platform")


def test_the_deploy_does_not_wait_for_the_simulator_but_the_demo_stage_does(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """It is ready only once the demo seed has given its turbines devices (ADR 0063)."""
    assert {"windops-simulator"} == azure_platform.AFTER_THE_SEED
    text = Path(azure_platform.__file__).read_text()
    assert "if name in AFTER_THE_SEED:\n            continue" in text
    seeded: list[dict[str, str]] = []
    calls: list[tuple[str, ...]] = []

    def run(command: list[str], **options: Any) -> Any:
        seeded.append(options["env"])
        assert command[1:] == ["-m", "scripts.setup.demo_seed"]
        return subprocess.CompletedProcess(command, 0)

    def kubectl(context: str, *arguments: str, **_: Any) -> str:
        calls.append(arguments)
        return ""

    read: list[tuple[str, str]] = []

    def secret(vault: str, name: str) -> str:
        read.append((vault, name))
        return f"value of {name}"

    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr(azure_platform, "kubectl", kubectl)
    monkeypatch.setattr(azure_platform, "seed_demo_secret", secret)
    outputs = {"gatewayFqdn": "windops.example", "keyVaultName": "kv-windops"}
    assert azure_platform.seed_demo(outputs, "windops-aks-staging") == 0
    # The seed runs against the cluster, with the public address the console is reached at.
    assert seeded[0]["WINDOPS_KUBE_CONTEXT"] == "windops-aks-staging"
    assert seeded[0]["WINDOPS_PUBLIC_URL"] == "https://windops.example"
    # And with what it reads locally from files and Secrets, here kept only in Key Vault.
    assert read == [("kv-windops", "windops-keycloak-admin-password"),
                    ("kv-windops", azure_platform.SIGNING_KEY)]  # fmt: skip
    passed = {name: seeded[0][name] for name in
              ("WINDOPS_KEYCLOAK_ADMIN_PASSWORD", "WINDOPS_INTERNAL_SIGNING_KEY")}  # fmt: skip
    assert passed == {name: f"value of {vault_name}" for name, (_, vault_name) in
                      zip(passed, read, strict=True)}  # fmt: skip
    assert [c[:3] for c in calls] == [
        ("rollout", "restart", "deployment/windops-simulator"),
        ("rollout", "status", "deployment/windops-simulator"),
    ]


def test_a_failed_demo_seed_stops_the_stage(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        subprocess, "run", lambda command, **_: subprocess.CompletedProcess(command, 1)
    )
    monkeypatch.setattr(azure_platform, "seed_demo_secret", lambda vault, name: "value")
    with pytest.raises(azure_deploy.AzureError, match="demo seed failed"):
        azure_platform.seed_demo(
            {"gatewayFqdn": "windops.example", "keyVaultName": "kv"}, "context"
        )


def test_the_public_address_comes_from_the_next_service_when_one_is_blocked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked: list[str] = []

    class Answer(io.BytesIO):
        def __enter__(self) -> "Answer":
            return self

    def urlopen(url: str, **_: Any) -> Answer:
        asked.append(url)
        if url == azure_deploy.IP_SERVICES[0]:
            raise ConnectionResetError(54, "Connection reset by peer")
        if url == azure_deploy.IP_SERVICES[1]:
            return Answer(b"<html>not an address</html>")
        return Answer(b"203.0.113.7\n")

    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    assert azure_deploy.public_ip() == "203.0.113.7"
    assert asked == list(azure_deploy.IP_SERVICES)


def test_no_public_address_names_every_service_that_failed(monkeypatch: pytest.MonkeyPatch) -> None:
    def urlopen(url: str, **_: Any) -> None:
        raise ConnectionResetError(54, "Connection reset by peer")

    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    with pytest.raises(azure_deploy.AzureError) as failure:
        azure_deploy.public_ip()
    assert all(service in str(failure.value) for service in azure_deploy.IP_SERVICES)
