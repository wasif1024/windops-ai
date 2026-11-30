#!/usr/bin/env python3
"""Measure what each workload uses at steady state, for the capacity record (M13.6, ADR 0051).

    make capacity                # 10 minutes of the live fleet, as it runs
    make capacity MINUTES=30

Every pod's CPU and memory, from metrics-server every 15 seconds, and how much of the time its CPU
limit held it back, from its cgroup's cpu.stat at the start and the end. Written, with each
workload's requests and limits as they are now, to docs/capacity/measured.json. The load tests'
peaks are in docs/load-tests/results. docs/capacity/README.md records what was chosen from both.
"""

import argparse
import json
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from scripts.lib.settings import KUBE_CONTEXT

REPOSITORY = Path(__file__).resolve().parents[3]
OUTPUT = REPOSITORY / "docs" / "capacity" / "measured.json"
NAMESPACES = (
    "windops-system",
    "windops-application",
    "windops-mcp",
    "windops-data",
    "windops-observability",
)
NAME = "app.kubernetes.io/name"


def kubectl(*arguments: str, namespace: str | None = None) -> str:
    scope = [f"--namespace={namespace}"] if namespace else []
    done = subprocess.run(
        ["kubectl", "--context", KUBE_CONTEXT, *scope, *arguments],
        capture_output=True, text=True, check=False,
    )  # fmt: skip
    return done.stdout


def millicores(value: str) -> int:
    if value.endswith("m"):
        return int(value[:-1])
    if value.endswith("n"):
        return int(value[:-1]) // 1_000_000
    return int(float(value) * 1000)


def mebibytes(value: str) -> int:
    units = {"Ki": 1 / 1024, "Mi": 1, "Gi": 1024}
    for unit, factor in units.items():
        if value.endswith(unit):
            return int(float(value[: -len(unit)]) * factor)
    return int(int(value) / 1024 / 1024)


def pods() -> dict[str, tuple[str, str]]:
    """Each running pod, as namespace/pod, to its namespace and workload."""
    found: dict[str, tuple[str, str]] = {}
    for namespace in NAMESPACES:
        listed = json.loads(kubectl("get", "pods", "--output=json", namespace=namespace) or "{}")
        for pod in listed.get("items", []):
            labels = pod["metadata"].get("labels", {})
            if pod["status"].get("phase") != "Running" or "job-name" in labels:
                continue
            found[f"{namespace}/{pod['metadata']['name']}"] = (namespace, labels.get(NAME, ""))
    return found


def throttling(pod: str) -> dict[str, int]:
    namespace, name = pod.split("/")
    out = kubectl("exec", name, "--", "cat", "/sys/fs/cgroup/cpu.stat", namespace=namespace)
    values = dict(line.split() for line in out.splitlines() if len(line.split()) == 2)
    return {key: int(values.get(key, 0)) for key in ("nr_periods", "nr_throttled", "usage_usec")}


def resources() -> dict[str, dict[str, Any]]:
    """Each workload's requests and limits, summed over its containers, as deployed now."""
    found: dict[str, dict[str, Any]] = {}
    for namespace in NAMESPACES:
        for kind in ("deployments", "statefulsets", "daemonsets"):
            listed = json.loads(kubectl("get", kind, "--output=json", namespace=namespace) or "{}")
            for item in listed.get("items", []):
                containers = item["spec"]["template"]["spec"]["containers"]
                name = item["spec"]["template"]["metadata"]["labels"].get(NAME, "")

                def total(part: str, key: str, convert: Any, containers: Any = containers) -> int:
                    return sum(
                        convert(c.get("resources", {}).get(part, {}).get(key, "0"))
                        for c in containers
                    )

                found[name] = {
                    "namespace": namespace,
                    "cpu_request_m": total("requests", "cpu", millicores),
                    "cpu_limit_m": total("limits", "cpu", millicores),
                    "memory_request_mi": total("requests", "memory", mebibytes),
                    "memory_limit_mi": total("limits", "memory", mebibytes),
                }
    return found


def spread(values: list[int]) -> dict[str, int]:
    ordered = sorted(values) or [0]
    return {
        "p50": ordered[len(ordered) // 2],
        "p95": ordered[min(len(ordered) - 1, int(0.95 * len(ordered)))],
        "max": ordered[-1],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--minutes", type=float, default=10)
    minutes = parser.parse_args().minutes
    running = pods()
    before = {pod: throttling(pod) for pod in running}
    samples: dict[str, dict[str, list[int]]] = {}
    nodes: list[dict[str, int]] = []
    deadline = time.monotonic() + minutes * 60
    print(f"Sampling {len(running)} pods for {minutes:g} minutes", flush=True)
    while time.monotonic() < deadline:
        for line in kubectl("top", "pods", "--all-namespaces", "--no-headers").splitlines():
            namespace, pod, cpu, memory = line.split()[:4]
            key = f"{namespace}/{pod}"
            if key in running:
                seen = samples.setdefault(key, {"cpu_m": [], "memory_mi": []})
                seen["cpu_m"].append(millicores(cpu))
                seen["memory_mi"].append(mebibytes(memory))
        node = kubectl("top", "node", "--no-headers").split()
        if len(node) >= 4:
            nodes.append({"cpu_m": millicores(node[1]), "memory_mi": mebibytes(node[3])})
        time.sleep(15)
    after = {pod: throttling(pod) for pod in running}
    declared = resources()
    workloads: dict[str, Any] = {}
    for pod, (namespace, name) in sorted(running.items()):
        if pod not in samples or not name:
            continue
        periods = after[pod]["nr_periods"] - before[pod]["nr_periods"]
        throttled = after[pod]["nr_throttled"] - before[pod]["nr_throttled"]
        entry = workloads.setdefault(name, {"namespace": namespace, "pods": 0})
        entry["pods"] += 1
        entry["cpu_m"] = spread(samples[pod]["cpu_m"])
        entry["memory_mi"] = spread(samples[pod]["memory_mi"])
        entry["throttled_share"] = round(throttled / periods, 3) if periods > 0 else None
        entry["declared"] = declared.get(name, {})
    body = {
        "measured_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "minutes": minutes,
        "node": {
            "cpu_m": spread([n["cpu_m"] for n in nodes]),
            "memory_mi": spread([n["memory_mi"] for n in nodes]),
        },
        "workloads": workloads,
    }
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(body, indent=2) + "\n")
    print(f"{'workload':<34} {'cpu p95':>8} {'max':>6} {'mem p95':>8} {'max':>6} {'thr':>6} "
          f"{'req/lim cpu':>12} {'req/lim mem':>12}")  # fmt: skip
    for name, w in sorted(workloads.items()):
        d = w["declared"]
        print(f"{name:<34} {w['cpu_m']['p95']:>7}m {w['cpu_m']['max']:>5}m "
              f"{w['memory_mi']['p95']:>6}Mi {w['memory_mi']['max']:>4}Mi "
              f"{(w['throttled_share'] or 0):>6.2f} "
              f"{d.get('cpu_request_m', 0):>5}/{d.get('cpu_limit_m', 0):<6} "
              f"{d.get('memory_request_mi', 0):>5}/{d.get('memory_limit_mi', 0):<6}")  # fmt: skip
    print(f"Recorded {OUTPUT.relative_to(REPOSITORY)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
