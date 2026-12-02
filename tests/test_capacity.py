"""Every workload sized from measurement, and every start given time to finish (M13.6, ADR 0051).

The figures are in docs/capacity/measured.json, from `make capacity`, and the load tests' peaks.
"""

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
MEASURED = json.loads((ROOT / "docs/capacity/measured.json").read_text())["workloads"]
SOURCES = (
    "infrastructure/kubernetes/overlays/local",
    "infrastructure/kubernetes/base/data",
    "infrastructure/kubernetes/base/observability",
    "infrastructure/gateway/etcd",
    "infrastructure/security/keycloak",
)
# The local profile (ADR 0001): 6 CPUs and 10 GB, of which the node keeps some for itself.
LOCAL_CPU_M, LOCAL_MEMORY_MI = 6000, 10 * 1024
# Our own Python services, which pay for a start in CPU (docs/capacity).
PYTHON_ROOTS = ("services/", "mcp-servers/", "simulator/")


def render(source: str) -> list[dict[str, Any]]:
    out = subprocess.run(
        ["kubectl", "kustomize", str(ROOT / source)], capture_output=True, text=True, check=True
    ).stdout
    return [d for d in yaml.safe_load_all(out) if d]


def workloads() -> dict[str, dict[str, Any]]:
    found = {}
    for source in SOURCES:
        for document in render(source):
            if document["kind"] in ("Deployment", "StatefulSet", "DaemonSet"):
                name = document["spec"]["template"]["metadata"]["labels"]["app.kubernetes.io/name"]
                found[name] = document["spec"]["template"]["spec"]["containers"][0]
    return found


WORKLOADS = workloads()


def mebibytes(value: str) -> int:
    value = str(value)
    return int(float(value[:-2]) * 1024) if value.endswith("Gi") else int(value[:-2])


def millicores(value: str) -> int:
    value = str(value)
    return int(value[:-1]) if value.endswith("m") else int(float(value) * 1000)


def python_service(name: str) -> bool:
    sources = list(ROOT.glob("services/*/deploy/deployment.yaml")) + list(
        ROOT.glob("mcp-servers/*/deploy/deployment.yaml")
    ) + [ROOT / "simulator/deploy/deployment.yaml"]  # fmt: skip
    return name != "windops-gateway" and any(
        f"app.kubernetes.io/name: {name}\n" in path.read_text() for path in sources
    )


@pytest.mark.parametrize("name", sorted(MEASURED))
def test_memory_is_sized_from_what_was_measured(name: str) -> None:
    container = WORKLOADS[name]
    limits, requests = container["resources"]["limits"], container["resources"]["requests"]
    measured = MEASURED[name]["memory_mi"]
    assert mebibytes(limits["memory"]) >= 1.25 * measured["max"], "room above the highest seen"
    assert mebibytes(requests["memory"]) >= measured["p50"], "the node reserves what it uses"


@pytest.mark.parametrize("name", sorted(n for n in WORKLOADS if python_service(n)))
def test_a_python_service_starts_in_seconds_and_is_given_minutes(name: str) -> None:
    """A start costs about 3 CPU-seconds. Throttled to 250m and crowded, it overran a 60-second
    window, was killed, and started again, which crowded the node more (ADR 0051)."""
    container = WORKLOADS[name]
    assert millicores(container["resources"]["limits"]["cpu"]) >= 1000
    startup = container.get("startupProbe")
    if startup is not None:
        assert startup["periodSeconds"] * startup["failureThreshold"] >= 180
    liveness = container["livenessProbe"]
    assert liveness.get("timeoutSeconds", 1) >= 5, "a busy pod is slow, not dead"


def test_what_every_workload_reserves_fits_the_local_profile() -> None:
    cpu = sum(millicores(c["resources"]["requests"]["cpu"]) for c in WORKLOADS.values())
    memory = sum(mebibytes(c["resources"]["requests"]["memory"]) for c in WORKLOADS.values())
    # Kubernetes, Cilium and cert-manager need the rest of the node.
    assert cpu <= LOCAL_CPU_M * 0.5, cpu
    assert memory <= LOCAL_MEMORY_MI * 0.75, memory


def template_resources() -> dict[str, dict[str, str]]:
    """The sizes `make service` gives a new service: a typical service's, measured."""
    text = (ROOT / "scripts/dev/service_template/deploy/deployment.yaml.tmpl").read_text()
    block = text[text.index("          resources:") :].split("\n")[1:7]
    sizes: dict[str, dict[str, str]] = {}
    section = ""
    for line in block:
        key, _, value = line.strip().partition(":")
        if not value.strip():
            section = key
        else:
            sizes.setdefault(section, {})[key] = value.strip()
    return sizes


def test_every_workload_was_measured_or_is_new_with_the_templates_sizes() -> None:
    """A service just made by `make service` runs nowhere yet: until `make capacity` measures it,
    it has the sizes a typical service was measured at."""
    template = template_resources()
    for name in sorted(set(WORKLOADS) - set(MEASURED)):
        resources = WORKLOADS[name]["resources"]
        assert {k: {n: str(v) for n, v in resources[k].items()} for k in resources} == template, (
            name
        )


DATA_STORES = ("windops-postgres", "windops-redis", "windops-nats", "windops-qdrant")


@pytest.mark.parametrize("name", DATA_STORES)
def test_a_busy_data_store_is_never_killed_for_answering_slowly(name: str) -> None:
    """Every service shares these. An exec probe inside the store shares its CPU limit, and
    timed out under load: PostgreSQL was killed 15 times in 11 hours (ADR 0051)."""
    container = WORKLOADS[name]
    liveness, readiness = container["livenessProbe"], container["readinessProbe"]
    assert "exec" not in liveness, "checked from outside the store"
    assert liveness.get("timeoutSeconds", 1) >= 5 and liveness.get("failureThreshold", 3) >= 6
    assert readiness.get("timeoutSeconds", 1) >= 5 and readiness.get("failureThreshold", 3) >= 3
