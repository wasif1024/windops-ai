#!/usr/bin/env python3
"""Prove every SRS 10.3 alert is loaded and routed by severity and owner (M13.7, ADR 0052).

Run after `make infra`, `make services` and `make telemetry-devices`. It proves:

- Prometheus has loaded every rule, each with its severity and owner;
- Alertmanager routes each owner and severity to its own receiver, as amtool tests the live config;
- end to end: samples a device sends for the wrong turbine are refused, WindopsTelemetryRejected
  fires, and it reaches the fleet owner's queue;
- a critical alert pages its owner, and holds back that owner's warnings in its namespace.

The synthetic alerts it sends expire in two minutes.
"""

import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import httpx
import yaml

from scripts.checks.fleet.telemetry import INGEST, device_token, samples
from scripts.lib.settings import KUBE_CONTEXT
from scripts.lib.tls_client import trust_cluster_ca
from scripts.setup.identity_seed import keycloak_public

OBSERVABILITY = "windops-observability"
RULES = "infrastructure/monitoring/prometheus/rules.yml"
OWNERS = ("platform", "fleet", "agents", "security", "evaluation")
SUFFIX = {"critical": "-page", "warning": "", "info": "-record"}
AMTOOL = ("amtool", "--alertmanager.url=http://localhost:9093")
CHECK_NAMESPACE = "windops-alerts-check"


def check(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(f"Failed: {message}")
    print(f"ok - {message}", flush=True)


def in_pod(target: str, *command: str) -> str:
    done = subprocess.run(
        ["kubectl", "--context", KUBE_CONTEXT, f"--namespace={OBSERVABILITY}", "exec", target,
         "--", *command],
        capture_output=True, text=True, check=False,
    )  # fmt: skip
    if done.returncode != 0:
        raise RuntimeError(f"{' '.join(command[:3])}: {done.stderr.strip()}")
    return done.stdout


def prometheus(path: str) -> Any:
    return json.loads(
        in_pod("windops-prometheus-0", "wget", "-qO-", f"http://localhost:9090{path}")
    )


MANAGER = "deploy/windops-alertmanager"


def alerts() -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = json.loads(
        in_pod(MANAGER, *AMTOOL, "alert", "query", "-a", "-i", "-s", "-o", "json")
    )
    return found


def check_rules() -> None:
    wanted = {
        r["alert"]
        for g in yaml.safe_load(Path(RULES).read_text())["groups"]
        for r in g["rules"]
        if "alert" in r
    }
    loaded = [r for g in prometheus("/api/v1/rules?type=alert")["data"]["groups"]
              for r in g["rules"]]  # fmt: skip
    names = {r["name"] for r in loaded}
    check(wanted <= names, f"Prometheus has loaded all {len(wanted)} alert rules")
    check(
        all(r["labels"].get("owner") in OWNERS and r["labels"].get("severity") in SUFFIX
            for r in loaded if r["name"] in wanted),
        "each with its severity and owner",
    )  # fmt: skip


def check_routes() -> None:
    config = "--config.file=/etc/alertmanager/alertmanager.yml"
    for owner in OWNERS:
        for severity, suffix in SUFFIX.items():
            labels = (f"owner={owner}", f"severity={severity}")
            got = in_pod(MANAGER, "amtool", "config", "routes", "test", config, *labels).strip()
            if got != f"{owner}{suffix}":
                raise RuntimeError(f"{owner}/{severity} went to {got}")
    check(True, f"Alertmanager routes each of {len(OWNERS)} owners at each severity to its own "
                "receiver")  # fmt: skip


def receivers_of(name: str, **labels: str) -> tuple[list[str], str]:
    for alert in alerts():
        found = alert["labels"]
        if found.get("alertname") == name and all(found.get(k) == v for k, v in labels.items()):
            return sorted(r["name"] for r in alert["receivers"]), alert["status"]["state"]
    return [], ""


def check_end_to_end() -> None:
    trust_cluster_ca()
    token = device_token("north-sea", "dogger-east-t01")
    batch = samples("dogger-east-t02", 60, int(time.time()), source="alerts-check")
    with keycloak_public():
        answer = httpx.post(INGEST, json={"samples": batch},
                            headers={"Authorization": f"Bearer {token}"}, timeout=15)  # fmt: skip
    rejected = len(answer.json().get("rejected", []))
    refused = "A device's 60 samples for another turbine were refused, each with its reason"
    check(answer.status_code == 200 and rejected == 60, refused)
    deadline = time.monotonic() + 300
    got: tuple[list[str], str] = ([], "")
    while time.monotonic() < deadline:
        got = receivers_of("WindopsTelemetryRejected", reason="wrong_turbine")
        if got[0]:
            break
        time.sleep(15)
    fired = f"WindopsTelemetryRejected fired and reached the fleet owner's queue: {got[0]}"
    check(got[0] == ["fleet"], fired)


def check_paging_and_inhibition() -> None:
    common = [f"namespace={CHECK_NAMESPACE}", "owner=platform", "--end=" + time.strftime(
        "%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + 120))]  # fmt: skip
    add = (MANAGER, *AMTOOL, "alert", "add")
    in_pod(*add, "alertname=WindopsAlertsCheck", "severity=critical", *common,
           "--annotation=summary=alerts-check page")  # fmt: skip
    in_pod(*add, "alertname=WindopsAlertsCheckQuiet", "severity=warning", *common,
           "--annotation=summary=alerts-check warning")  # fmt: skip
    time.sleep(5)
    page = receivers_of("WindopsAlertsCheck", namespace=CHECK_NAMESPACE)
    quiet = receivers_of("WindopsAlertsCheckQuiet", namespace=CHECK_NAMESPACE)
    check(page == (["platform-page"], "active"), f"A critical alert pages its owner: {page}")
    check(quiet[1] == "suppressed",
          f"and holds back that owner's warnings in its namespace: {quiet[1]}")  # fmt: skip


def main() -> int:
    try:
        check_rules()
        check_routes()
        check_paging_and_inhibition()
        check_end_to_end()
    except (RuntimeError, OSError, httpx.HTTPError, ValueError) as error:
        print(f"{type(error).__name__}: {error}", file=sys.stderr)
        return 1
    print("Alerts check passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
