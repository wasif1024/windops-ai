"""The smoke test and the full flow, run on Azure through the WAF as locally (ADR 0065)."""

import json
import os
import subprocess
from pathlib import Path
from typing import Any

import httpx
import pytest

from scripts.checks import smoke
from scripts.lib import database
from scripts.setup import identity_seed

ROOT = Path(__file__).resolve().parent.parent
REAL_CLIENT = httpx.Client
PIPELINE = (ROOT / "infrastructure/azure/pipelines/azure-pipelines.yml").read_text()


def test_a_database_belongs_to_the_deployment_of_the_same_name() -> None:
    assert database.deployment_of("windops_fault_detection") == "windops-fault-detection"
    assert database.deployment_of("windops_approval") == "windops-approval"


def ran(monkeypatch: pytest.MonkeyPatch) -> list[tuple[list[str], Any]]:
    calls: list[tuple[list[str], Any]] = []

    def run(command: list[str], **options: Any) -> subprocess.CompletedProcess[str]:
        calls.append((command, options.get("input")))
        return subprocess.CompletedProcess(command, 0, "1\n", "")

    monkeypatch.setattr(subprocess, "run", run)
    return calls


def test_locally_sql_signs_in_at_the_postgresql_pod(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(database.IN_SERVICE_PODS, raising=False)
    calls = ran(monkeypatch)
    database.as_service("windops_maintenance", "SELECT 1", all_tenants=True)
    command, given = calls[0]
    assert "windops-postgres-0" in command and "psql" in command and given is None
    assert (
        command[-1] == "--command=SELECT set_config('windops.all_tenants', 'on', false); SELECT 1"
    )


def test_on_azure_sql_runs_in_the_services_pod_with_the_statement_on_stdin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(database.IN_SERVICE_PODS, "on")
    calls = ran(monkeypatch)
    database.as_service("windops_maintenance", "DELETE FROM x; SELECT 1", all_tenants=True)
    command, given = calls[0]
    assert "deployment/windops-maintenance" in command and "psql" not in command
    assert command[-3:] == ["windops_migrations", "sql", "--all-tenants"]
    # Not on the command line, where a process listing would show it.
    assert given == "DELETE FROM x; SELECT 1" and not any("DELETE" in part for part in command)


@pytest.mark.parametrize("module", ["telemetry", "asset", "fault_rules", "maintenance"])
def test_the_full_flows_sql_helpers_all_go_through_the_one_helper(module: str) -> None:
    source = (ROOT / f"scripts/checks/fleet/{module}.py").read_text()
    assert "windops-postgres-0" not in source and "as_service(" in source


def test_the_public_address_on_azure_is_reached_as_it_is_with_its_own_certificate(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    certificate = tmp_path / "public.pem"
    # Put back afterwards: keycloak_public sets it for the whole process.
    monkeypatch.setenv("SSL_CERT_FILE", os.environ.get("SSL_CERT_FILE", ""))
    monkeypatch.setattr(identity_seed, "PUBLIC_URL", "https://windops-staging.example.com/auth")
    monkeypatch.setenv(identity_seed.PUBLIC_CA_VARIABLE, str(certificate))

    def no_forward(*_: Any, **__: Any) -> Any:
        raise AssertionError("port-forwarded to the public address")

    monkeypatch.setattr(identity_seed, "port_forward", no_forward)
    monkeypatch.setattr(identity_seed, "trust_cluster_ca", no_forward)
    with identity_seed.keycloak_public() as public:
        assert public == "https://windops-staging.example.com/auth"
        assert os.environ["SSL_CERT_FILE"] == str(certificate)
    assert identity_seed.on_this_machine("https://localhost:9443/auth")
    assert not identity_seed.on_this_machine("https://windops.westeurope.cloudapp.azure.com")


def test_on_azure_the_demo_passwords_come_from_the_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(identity_seed.DEMO_PASSWORDS_VARIABLE, json.dumps({"north-sea": "p"}))

    def no_cluster(*_: Any, **__: Any) -> Any:
        raise AssertionError("read the cluster's Secret")

    monkeypatch.setattr(subprocess, "run", no_cluster)
    assert identity_seed.read_demo_passwords() == {"north-sea": "p"}


def alert(name: str, severity: str, condition: str = "Fired") -> dict[str, Any]:
    rule = f"/subscriptions/s/resourceGroups/rg/providers/Microsoft.AlertsManagement/{name}"
    return {"name": name, "properties": {"essentials": {
        "severity": severity, "monitorCondition": condition, "alertRule": rule}}}  # fmt: skip


def test_only_our_critical_alerts_still_firing_on_azure_count() -> None:
    alerts = [
        alert("prg-windops-staging-windops-platform", "Sev1"),
        alert("prg-windops-staging-windops-events", "Sev1", condition="Resolved"),
        alert("windops-servicebus-backlog-staging", "Sev2"),
        alert("someone-elses-rule", "Sev0"),
    ]
    assert smoke.critical_on_azure(alerts) == ["prg-windops-staging-windops-platform"]


def test_on_azure_prometheus_is_asked_at_its_query_address_with_a_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked: list[tuple[str, dict[str, str], dict[str, str]]] = []

    def post(url: str, **options: Any) -> httpx.Response:
        asked.append((url, options["data"], options["headers"]))
        body = {"status": "success", "data": {"resultType": "vector", "result": []}}
        return httpx.Response(200, json=body)

    monkeypatch.setattr(httpx, "post", post)
    monkeypatch.setenv(smoke.PROMETHEUS_URL, "https://amw.prometheus.monitor.azure.com/")
    monkeypatch.setenv(smoke.PROMETHEUS_TOKEN, "token")
    smoke.query("count(up)")
    url, form, headers = asked[0]
    assert url == "https://amw.prometheus.monitor.azure.com/api/v1/query"
    assert form == {"query": "count(up)"} and headers["Authorization"] == "Bearer token"


def test_no_telemetry_series_at_all_is_not_fresh(monkeypatch: pytest.MonkeyPatch) -> None:
    """Nothing scraped would otherwise pass: no series is over five minutes old."""
    empty = {"resultType": "vector", "result": []}
    monkeypatch.setattr(smoke, "query", lambda _: empty)
    monkeypatch.setattr(smoke, "critical_firing", list)
    monkeypatch.setattr(smoke, "failures", [])
    smoke.check_signals()
    assert smoke.failures == ["every demo turbine's telemetry is fresh (0 reporting)"]


def test_the_check_is_given_what_it_reads_locally_from_the_cluster(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from scripts.setup import azure_gateway, azure_platform

    monkeypatch.setattr(azure_gateway, "public_certificate", lambda _: "PEM")
    monkeypatch.setattr(azure_platform, "az", lambda *arguments: "value")
    monkeypatch.setattr(azure_platform, "seed_demo_secret", lambda vault, name: f"{name} secret")
    config = {"subscription": "sub", "environment": "staging"}
    outputs = {"keyVaultName": "kv", "gatewayFqdn": "windops.example.com",
               "dataResourceGroup": "rg-windops-staging-data"}  # fmt: skip
    found = azure_platform.check_environment(config, outputs, "aks", tmp_path)
    assert found["WINDOPS_PUBLIC_URL"] == "https://windops.example.com"
    assert found["WINDOPS_KUBE_CONTEXT"] == "aks"
    assert found[database.IN_SERVICE_PODS]
    assert found[identity_seed.DEMO_PASSWORDS_VARIABLE] == "windops-demo-passwords secret"
    assert Path(found[identity_seed.PUBLIC_CA_VARIABLE]).read_text() == "PEM"
    assert found[smoke.AZURE_SUBSCRIPTION] == "sub"
    for name in ("WINDOPS_INTERNAL_SIGNING_KEY", "WINDOPS_KEYCLOAK_ADMIN_PASSWORD",
                 smoke.PROMETHEUS_URL, smoke.PROMETHEUS_TOKEN):  # fmt: skip
        assert found[name], name


def test_the_flow_stage_runs_after_prove_and_before_the_compute_is_removed() -> None:
    flow = PIPELINE.index("- stage: Flow")
    assert PIPELINE.index("- stage: Prove") < flow < PIPELINE.index("- stage: RemoveCompute")
    assert "dependsOn: [Deploy, Platform, Demo, Prove, Flow, Release]" in PIPELINE
    stage = PIPELINE[flow : PIPELINE.index("- stage: RemoveCompute")]
    assert stage.index("azure_deploy smoke") < stage.index("azure_deploy flow")


def test_the_pipeline_and_the_operator_may_read_managed_prometheus() -> None:
    bicep = (ROOT / "infrastructure/azure/bicep/modules/data.bicep").read_text()
    grant = bicep[bicep.index("resource adminPrometheus") :]
    grant = grant[: grant.index("\n]\n")]
    assert "for admin in admins" in grant and "scope: prometheus" in grant
    assert "roles.monitoringDataReader" in grant


def test_the_waf_lets_keycloaks_own_tokens_past_its_sql_rules_alone() -> None:
    """Random base64url reads as SQL comments to rule 942440, so sign-ins failed at random."""
    bicep = (ROOT / "infrastructure/azure/bicep/modules/compute.bicep").read_text()
    for name in ("'KC_'", "'AUTH_SESSION_ID'", "'code'", "'refresh_token'", "'session_code'"):
        assert name in bicep, name
    policy = bicep[bicep.index("resource firewall") : bicep.index("resource gateway ")]
    assert "for item in keycloakTokens" in policy
    assert "ruleGroups: [{ ruleGroupName: 'SQLI' }]" in policy and "mode: 'Prevention'" in policy
    logs = bicep[bicep.index("resource gatewayLogs") :]
    assert "scope: gateway" in logs and "ApplicationGatewayFirewallLog" in logs


def login_form_answered(monkeypatch: pytest.MonkeyPatch, status: int) -> str | None:
    from scripts.checks.identity import identity

    def answer(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, text='<form action="https://idp.example/login-actions/a">')
        return httpx.Response(status, headers={"Location": "https://app.example/callback?code=c"})

    monkeypatch.setattr(
        httpx, "Client",
        lambda **options: REAL_CLIENT(transport=httpx.MockTransport(answer), **options),
    )  # fmt: skip
    return identity.Realm("https://idp.example/auth").authorization_code("a@b", "p", "x")


def test_a_refused_password_is_none_but_a_refusal_by_the_gateway_says_so(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert login_form_answered(monkeypatch, 302) == "c"
    assert login_form_answered(monkeypatch, 200) is None
    with pytest.raises(RuntimeError, match="answered 403"):
        login_form_answered(monkeypatch, 403)
