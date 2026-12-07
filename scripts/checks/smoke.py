#!/usr/bin/env python3
"""The smoke test: is the platform up and doing its job? (SRS 11.4, M14.5)

After `make seed-demo`, in a few minutes, and changing nothing:

- **health:** every Deployment and StatefulSet in the WindOps namespaces has all its replicas
  ready;
- **login:** each demo tenant's operator signs in through the gateway, as a browser does, with
  OIDC;
- **gRPC:** Web BFF answers who they are and their fleet, which it asks the Identity,
  Authorization, Asset and Telemetry services for over mutual-TLS gRPC;
- **a demo case:** each tenant's recorded fault has its case, waiting for a person's review,
  with its report, and the other tenant cannot see it;
- **live data:** every demo turbine's telemetry is fresh;
- **alerts:** nothing critical is firing.

    make smoke-test

On Azure (`make azure-smoke`, the pipeline's Flow stage) the same checks go through App Gateway's
WAF, and the signals come from Azure Monitor: managed Prometheus, which scrapes the same metrics,
and the alerts its rules fire. The deploy names them in the environment (ADR 0065).
"""

import json
import os
import ssl
import subprocess
import sys
from typing import Any

import httpx

from scripts.checks.agents.progress import API, Operator
from scripts.checks.identity.identity import Realm
from scripts.dev.prometheus import PrometheusError, ask
from scripts.lib.settings import KUBE_CONTEXT
from scripts.setup.demo_seed import DEMO_FAULTS, WAITING
from scripts.setup.identity_seed import keycloak_public

NAMESPACES = ("windops-system", "windops-application", "windops-mcp", "windops-data",
              "windops-observability")  # fmt: skip
failures: list[str] = []


def check(condition: bool, message: str, detail: str = "") -> None:
    if condition:
        print(f"ok - {message}", flush=True)
        return
    failures.append(message)
    print(f"not ok - {message}\n  {detail.strip()[:500]}", flush=True)


def unready(listing: dict[str, Any]) -> list[str]:
    """Each workload with fewer replicas ready than it asks for."""
    return [
        f"{item['metadata']['namespace']}/{item['metadata']['name']}"
        for item in listing["items"]
        if item["metadata"]["namespace"] in NAMESPACES
        and item["status"].get("readyReplicas", 0) < item["spec"].get("replicas", 0)
    ]


def check_health() -> None:
    result = subprocess.run(
        ["kubectl", "--context", KUBE_CONTEXT, "get", "deployments,statefulsets",
         "--all-namespaces", "--output=json"],
        capture_output=True, text=True, check=False,
    )  # fmt: skip
    if result.returncode != 0:
        check(False, "the cluster answers", result.stderr)
        return
    listing = json.loads(result.stdout)
    waiting = unready(listing)
    counted = sum(1 for i in listing["items"] if i["metadata"]["namespace"] in NAMESPACES)
    check(not waiting, f"all {counted} WindOps workloads are ready", ", ".join(waiting))


def get(operator: Operator, path: str) -> httpx.Response:
    return httpx.get(f"{API}{path}", headers=operator.headers(), timeout=30)


def turbines(fleet: dict[str, Any]) -> list[dict[str, Any]]:
    return [turbine for farm in fleet.get("wind_farms", []) for turbine in farm.get("turbines", [])]


def check_tenant(operator: Operator, other: Operator, tenant: str) -> None:
    me = get(operator, "/me")
    check(me.status_code == 200 and me.json().get("tenant_id") == tenant,
          f"{tenant}'s operator signs in, and Web BFF knows them", me.text)  # fmt: skip
    fleet = get(operator, "/fleet")
    found = turbines(fleet.json()) if fleet.status_code == 200 else []
    check(bool(found), f"{tenant}'s fleet comes back over gRPC: {len(found)} turbines", fleet.text)

    fault = next(f for f in DEMO_FAULTS if f.tenant == tenant)
    listed = get(operator, f"/investigations?turbine_id={fault.turbine}&all=true")
    cases = [c for c in listed.json() if c["status"] != "cancelled"] if listed.is_success else []
    case = cases[0] if cases else None
    check(case is not None and case["status"] in WAITING,
          f"{tenant}'s demo case on {fault.turbine} waits for review",
          listed.text if case is None else json.dumps(case)[:400])  # fmt: skip
    if case is None:
        return
    report = get(operator, f"/investigations/{case['case_id']}/report")
    check(report.status_code == 200, f"and its report is there: {case['title']}", report.text)
    hidden = get(other, f"/investigations/{case['case_id']}")
    check(hidden.status_code == 404, "and the other tenant cannot find it", hidden.text)


# Set by the Azure deploy: managed Prometheus's query address, a token for it, and the subscription
# whose Azure Monitor alerts to read.
PROMETHEUS_URL = "WINDOPS_PROMETHEUS_QUERY_URL"
PROMETHEUS_TOKEN = "WINDOPS_PROMETHEUS_TOKEN"  # noqa: S105  # A variable's name.
AZURE_SUBSCRIPTION = "WINDOPS_AZURE_SUBSCRIPTION"
# Azure Monitor's severities for what the local rules call critical.
CRITICAL_SEVERITIES = ("Sev0", "Sev1")


def query(promql: str) -> dict[str, Any]:
    """An instant query, of the local Prometheus or of Azure's managed one."""
    address = os.environ.get(PROMETHEUS_URL)
    if not address:
        found: dict[str, Any] = ask("query", {"query": promql})
        return found
    # Azure's public roots: SSL_CERT_FILE may hold only the WAF's certificate by now.
    import certifi

    answer = httpx.post(
        f"{address.rstrip('/')}/api/v1/query", data={"query": promql}, timeout=30,
        headers={"Authorization": f"Bearer {os.environ.get(PROMETHEUS_TOKEN, '')}"},
        verify=ssl.create_default_context(cafile=certifi.where()),
    )  # fmt: skip
    if answer.status_code != 200:
        raise PrometheusError(f"{answer.status_code} {answer.text[:300]}")
    body = answer.json()
    if body.get("status") != "success":
        raise PrometheusError(body.get("error", "no answer"))
    data: dict[str, Any] = body["data"]
    return data


def azure_alerts(subscription: str) -> list[dict[str, Any]]:
    """Azure Monitor's alerts fired in the last day, as `az rest` lists them."""
    url = (
        f"https://management.azure.com/subscriptions/{subscription}/providers/"
        "Microsoft.AlertsManagement/alerts?api-version=2019-05-05-preview"
        "&monitorCondition=Fired&timeRange=1d"
    )
    # az trusts Azure's public roots, not the WAF's certificate.
    environment = {k: v for k, v in os.environ.items() if k != "SSL_CERT_FILE"}
    result = subprocess.run(
        ["az", "rest", "--method", "get", "--url", url],
        capture_output=True, text=True, check=False, env=environment,
    )  # fmt: skip
    if result.returncode != 0:
        raise PrometheusError(f"Azure Monitor's alerts: {result.stderr.strip()[:300]}")
    found: list[dict[str, Any]] = json.loads(result.stdout).get("value", [])
    return found


def critical_on_azure(alerts: list[dict[str, Any]]) -> list[str]:
    """Our rules' alerts still firing at a critical severity, by rule name."""
    names = set()
    for alert in alerts:
        essentials = alert.get("properties", {}).get("essentials", {})
        rule = str(essentials.get("alertRule", "")).rsplit("/", 1)[-1]
        if (
            essentials.get("monitorCondition") == "Fired"
            and essentials.get("severity") in CRITICAL_SEVERITIES
            and "windops" in rule.lower()
        ):
            names.add(alert.get("name") or rule)
    return sorted(names)


def critical_firing() -> list[str]:
    if subscription := os.environ.get(AZURE_SUBSCRIPTION):
        return critical_on_azure(azure_alerts(subscription))
    return sorted({
        a["labels"]["alertname"] for a in ask("alerts")["alerts"]
        if a["state"] == "firing" and a["labels"].get("severity") == "critical"
    })  # fmt: skip


def counted(data: dict[str, Any]) -> int:
    return int(float(data["result"][0]["value"][1])) if data["result"] else 0


def check_signals() -> None:
    try:
        reporting = counted(query("count(windops_telemetry_sample_age_seconds)"))
        stale = counted(query("count(windops_telemetry_sample_age_seconds > 300)"))
        critical = critical_firing()
    except PrometheusError as error:
        check(False, "Prometheus answers", str(error))
        return
    # Not just no stale series: none at all would mean nothing is scraped.
    check(
        reporting > 0 and stale == 0,
        f"every demo turbine's telemetry is fresh ({reporting} reporting)",
        f"{stale} stale",
    )
    check(not critical, "nothing critical is firing", ", ".join(critical))


def main() -> int:
    check_health()
    tenants = [fault.tenant for fault in DEMO_FAULTS]
    try:
        with keycloak_public() as public:
            realm = Realm(public)
            operators = {tenant: Operator(realm, tenant) for tenant in tenants}
            for index, tenant in enumerate(tenants):
                other = operators[tenants[(index + 1) % len(tenants)]]
                check_tenant(operators[tenant], other, tenant)
    except (RuntimeError, httpx.HTTPError) as error:
        check(False, "the demo operators sign in through the gateway", str(error))
    check_signals()
    if failures:
        print(f"{len(failures)} failed", file=sys.stderr)
        return 1
    print("The platform is up: healthy, signed in, answering over gRPC, with its demo cases")
    return 0


if __name__ == "__main__":
    sys.exit(main())
