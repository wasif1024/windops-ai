#!/usr/bin/env python3
"""Prove gRPC calls spread across replicas, and an autoscaler adds them under load (ADR 0049).

K8S-003 and K8S-004, on the local cluster, with the two demonstration services: the gateway calls
the sample caller over HTTP, and it calls the sample responder over signed gRPC. The local overlay
runs one replica each with no autoscaling (K8S-007), so this check turns it on for the responder
alone, and puts everything back as it was at the end.

- **Spread:** with three responder replicas, a hundred requests reach all three, and none takes
  most of them. The responder's Service is headless, and every channel uses round robin.
- **Autoscaling:** an autoscaler on the responder, from metrics-server's CPU figures, adds a
  replica while requests keep it busy.

Run `make sample-check` once first, so the sample services and the gateway route exist.
"""

import json
import re
import subprocess
import sys
import threading
import time
from collections import Counter

import httpx

from scripts.lib.settings import KUBE_CONTEXT
from scripts.lib.tls_client import trust_cluster_ca
from scripts.setup.gateway_routes import port_forward

APPLICATION, SYSTEM = "windops-application", "windops-system"
CALLER, RESPONDER = "windops-sample-caller", "windops-sample-responder"
REQUESTS = 100
REPLICAS = 3
# Low enough that steady requests pass it, so the check need not overload the node.
TARGET = "15m"
LOAD_SECONDS = 240
CALL = re.compile(r'"rpc_method": "/windops\.sample\.v1\.SampleResponderService/Echo"')
AUTOSCALER = f"""
apiVersion: autoscaling/v2
kind: HorizontalPodAutoscaler
metadata:
  name: {RESPONDER}
  namespace: {APPLICATION}
  labels:
    app.kubernetes.io/part-of: windops
spec:
  scaleTargetRef: {{apiVersion: apps/v1, kind: Deployment, name: {RESPONDER}}}
  minReplicas: 1
  maxReplicas: 2
  metrics:
    - type: Resource
      resource: {{name: cpu, target: {{type: AverageValue, averageValue: {TARGET}}}}}
"""


def check(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(f"Failed: {message}")
    print(f"ok - {message}", flush=True)


def kubectl(*arguments: str, stdin: str | None = None) -> str:
    done = subprocess.run(
        ["kubectl", "--context", KUBE_CONTEXT, f"--namespace={APPLICATION}", *arguments],
        input=stdin, capture_output=True, text=True, check=False,
    )  # fmt: skip
    if done.returncode != 0:
        raise RuntimeError(f"kubectl {' '.join(arguments)}: {done.stderr.strip()}")
    return done.stdout


def scale(name: str, replicas: int) -> None:
    kubectl("scale", f"deployment/{name}", f"--replicas={replicas}")
    kubectl("rollout", "status", f"deployment/{name}", "--timeout=180s")


def responders() -> list[str]:
    found = json.loads(
        kubectl(
            "get",
            "pods",
            f"--selector=app.kubernetes.io/name={RESPONDER}",
            "--field-selector=status.phase=Running",
            "--output=json",
        )
    )
    pods = [p for p in found["items"] if not p["metadata"].get("deletionTimestamp")]
    return sorted(p["metadata"]["name"] for p in pods)


def calls_since(pod: str, since: str) -> int:
    logs = kubectl("logs", pod, f"--since-time={since}")
    return len(CALL.findall(logs))


def echo(client: httpx.Client) -> bool:
    try:
        return client.get("/sample/echo", params={"message": "spread"}).status_code == 200
    except httpx.HTTPError:
        return False


def check_spread(base: str) -> None:
    scale(RESPONDER, REPLICAS)
    # A caller's channel resolves the name when it connects. Servers close connections after five
    # minutes so callers find new replicas then; the check restarts the caller to not wait.
    kubectl("rollout", "restart", f"deployment/{CALLER}")
    kubectl("rollout", "status", f"deployment/{CALLER}", "--timeout=180s")
    pods = responders()
    check(len(pods) == REPLICAS, f"{REPLICAS} responder replicas are running")
    with httpx.Client(base_url=base, timeout=10) as client:
        # The gateway finds the restarted caller within seconds: wait until it answers steadily.
        streak, deadline = 0, time.monotonic() + 120
        while streak < 5 and time.monotonic() < deadline:
            streak = streak + 1 if echo(client) else 0
            time.sleep(0 if streak else 2)
        check(streak >= 5, "The gateway reaches the restarted caller")
        time.sleep(1)
        since = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        answered = sum(echo(client) for _ in range(REQUESTS))
    check(answered == REQUESTS, f"All {REQUESTS} requests through the gateway were answered")
    time.sleep(3)
    counts = Counter({pod: calls_since(pod, since) for pod in pods})
    shown = ", ".join(str(n) for n in counts.values())
    check(sum(counts.values()) >= REQUESTS, f"The responders logged every call ({shown})")
    check(
        all(n > 0 for n in counts.values()) and max(counts.values()) <= REQUESTS * 0.6,
        f"Calls spread across all {REPLICAS} replicas, none taking most of them: {shown} (K8S-004)",
    )


def check_autoscaler(base: str) -> None:
    scale(RESPONDER, 1)
    kubectl("apply", "--filename=-", stdin=AUTOSCALER)
    stop = threading.Event()

    def load() -> None:
        with httpx.Client(base_url=base, timeout=10) as client:
            while not stop.is_set():
                echo(client)

    workers = [threading.Thread(target=load, daemon=True) for _ in range(8)]
    for worker in workers:
        worker.start()
    deadline, scaled, reading = time.monotonic() + LOAD_SECONDS, False, ""
    try:
        while time.monotonic() < deadline:
            time.sleep(15)
            status = json.loads(kubectl("get", "hpa", RESPONDER, "--output=json"))["status"]
            current = status.get("currentMetrics") or []
            if current:
                reading = current[0]["resource"]["current"].get("averageValue", "")
            if status.get("desiredReplicas", 1) >= 2 and len(responders()) >= 2:
                scaled = True
                break
    finally:
        stop.set()
        for worker in workers:
            worker.join(timeout=15)
    check(bool(reading), f"The autoscaler reads the responder's CPU from metrics-server: {reading}")
    check(scaled, f"Under load above {TARGET} a pod, the autoscaler added a replica (K8S-003)")


def main() -> int:
    trust_cluster_ca()
    try:
        with port_forward("service/windops-gateway", SYSTEM, 443) as port:
            base = f"https://127.0.0.1:{port}"
            try:
                check_spread(base)
                check_autoscaler(base)
            finally:
                # As the local overlay has it: one replica each, and no autoscaler (K8S-007).
                subprocess.run(
                    ["kubectl", "--context", KUBE_CONTEXT, f"--namespace={APPLICATION}", "delete",
                     "hpa", RESPONDER, "--ignore-not-found"],
                    capture_output=True, check=False,
                )  # fmt: skip
                scale(RESPONDER, 1)
        print("Autoscaling check passed")
    except (RuntimeError, OSError, httpx.HTTPError) as error:
        print(f"{type(error).__name__}: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
