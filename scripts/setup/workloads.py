#!/usr/bin/env python3
"""Give the node room, and bring the workloads back after (docs/runbooks/recovery.md).

make pause-workloads   scale the application, MCP and observability workloads to 0, saving
                       their replicas
make resume-workloads  bring them back, four at a time, each batch ready before the next

The data stores, Keycloak, the gateway and the system services keep running, and so does the
OpenTelemetry Collector, so nothing is lost while paused. Pausing twice keeps the first counts.
"""

import json
import subprocess
import sys
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from scripts.lib.settings import KUBE_CONTEXT

REPOSITORY = Path(__file__).resolve().parents[2]
SAVED = REPOSITORY / "infrastructure" / "minikube" / "paused-workloads.local.json"
NAMESPACES = ("windops-application", "windops-mcp", "windops-observability")
# The collector takes in every service's traces and metrics, and is light.
KEPT = frozenset({"windops-otel-collector"})
BATCH = 4
READY_SECONDS = 400


@dataclass(frozen=True)
class Workload:
    namespace: str
    kind: str
    name: str
    replicas: int


def kubectl(*arguments: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["kubectl", "--context", KUBE_CONTEXT, "--request-timeout=120s", *arguments],
        capture_output=True, text=True, check=check,
    )  # fmt: skip


def running(listing: dict[str, Any], kind: str) -> list[Workload]:
    """The workloads in a listing with replicas to pause."""
    return [
        Workload(
            item["metadata"]["namespace"], kind, item["metadata"]["name"], item["spec"]["replicas"]
        )
        for item in listing["items"]
        if item["metadata"]["namespace"] in NAMESPACES
        and item["metadata"]["name"] not in KEPT
        and item["spec"].get("replicas", 0) > 0
    ]


def merged(saved: Iterable[Workload], found: Iterable[Workload]) -> list[Workload]:
    """Saved counts win, so pausing again never records the zeros it left."""
    by_key = {(w.namespace, w.kind, w.name): w for w in found}
    by_key.update({(w.namespace, w.kind, w.name): w for w in saved})
    return sorted(by_key.values(), key=lambda w: (w.namespace, w.kind, w.name))


def batches(workloads: Sequence[Workload], size: int = BATCH) -> list[list[Workload]]:
    """The services first, so the platform works again soonest, and observability last."""
    ordered = sorted(
        workloads, key=lambda w: (w.namespace == "windops-observability", w.namespace, w.name)
    )
    return [list(ordered[i : i + size]) for i in range(0, len(ordered), size)]


def read_saved(path: Path = SAVED) -> list[Workload]:
    if not path.exists():
        return []
    return [Workload(**item) for item in json.loads(path.read_text())]


def load() -> str:
    # minikube ssh reads stdin, so give it none: in a loop it would swallow the loop's input.
    result = subprocess.run(
        ["minikube", "-p", KUBE_CONTEXT, "ssh", "--", "cat", "/proc/loadavg"],
        stdin=subprocess.DEVNULL, capture_output=True, text=True, check=False,
    )  # fmt: skip
    return " ".join(result.stdout.split()[:3]) or "unknown"


def pause() -> int:
    found = [
        workload
        for kind, resource in (("deployment", "deployments"), ("statefulset", "statefulsets"))
        for workload in running(
            json.loads(kubectl("get", resource, "--all-namespaces", "--output=json").stdout), kind
        )
    ]
    workloads = merged(read_saved(), found)
    SAVED.write_text(json.dumps([asdict(w) for w in workloads], indent=2) + "\n")
    for workload in found:
        kubectl(
            "scale",
            f"{workload.kind}/{workload.name}",
            f"--namespace={workload.namespace}",
            "--replicas=0",
        )
    print(
        f"Paused {len(found)} workloads; {len(workloads)} saved in {SAVED.name}."
        f" Node load: {load()}"
    )
    print("Run make resume-workloads once the load is below 10.")
    return 0


def resume() -> int:
    workloads = read_saved()
    if not workloads:
        print("Nothing is paused.")
        return 0
    failed = []
    for batch in batches(workloads):
        for w in batch:
            kubectl(
                "scale",
                f"{w.kind}/{w.name}",
                f"--namespace={w.namespace}",
                f"--replicas={w.replicas}",
            )
        for w in batch:
            ready = kubectl(
                "rollout", "status", f"{w.kind}/{w.name}", f"--namespace={w.namespace}",
                f"--timeout={READY_SECONDS}s", check=False,
            ).returncode == 0  # fmt: skip
            print(f"{'ready' if ready else 'NOT READY'} {w.namespace}/{w.name}", flush=True)
            if not ready:
                failed.append(w)
        print(f"Node load: {load()}", flush=True)
    if failed:
        SAVED.write_text(json.dumps([asdict(w) for w in failed], indent=2) + "\n")
        print(f"{len(failed)} not ready; kept in {SAVED.name}. Look at them, then run this again.")
        return 1
    SAVED.unlink()
    print(f"Every one of {len(workloads)} workloads is back.")
    return 0


def main(arguments: Sequence[str] = sys.argv[1:]) -> int:
    action = {"pause": pause, "resume": resume}.get(arguments[0] if arguments else "")
    if action is None:
        print("Usage: python -m scripts.setup.workloads pause | resume", file=sys.stderr)
        return 2
    try:
        return action()
    except subprocess.CalledProcessError as error:
        print(f"kubectl failed: {error.stderr.strip()}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
