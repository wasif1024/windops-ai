#!/usr/bin/env python3
"""Load tests on the local cluster: telemetry, concurrent investigations, gateway limits and
independent scaling (SRS 10.8, M13.5, ADR 0050).

    make load-test                     # every scenario, about 25 minutes
    make load-test SCENARIO=telemetry  # one: telemetry, scaling, gateway or investigations

SRS 11.6 asks for baselines measured before any target is set, so this measures, records and
reports. It checks only what must hold whatever the figures: nothing is lost, the gateway's limits
hold, and a service scales without the others moving. Each result goes to
docs/load-tests/results/<scenario>.json, which M13.6 reads for the capacity record.

Telemetry load runs inside the cluster, beside the simulator and with its device credentials, so
it arrives as devices send it and a port-forward never limits it. The rest are calls a person or
the console makes, through a port-forward to the gateway.
"""

import argparse
import json
import platform
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from scripts.checks.gates.phase_10 import CALM_LOAD
from scripts.lib.settings import KUBE_CONTEXT

REPOSITORY = Path(__file__).resolve().parents[3]
RESULTS = REPOSITORY / "docs" / "load-tests" / "results"
RUNNER = Path(__file__).with_name("ingest_runner.py")
APPLICATION = "windops-application"
JOB = "windops-load-ingest"
# Samples a second through the gateway: 1x to 80x the demo fleet's 13 a second. At batches of 10,
# even the last keeps each device below its own limit of 10 requests a second (SRS 7.5).
TELEMETRY_STEPS = (13, 65, 130, 260, 520, 780, 1040)
STEP_SECONDS = 45
# The fixed rate the scaling scenario compares one and two Telemetry replicas at: past what one
# replica takes within its CPU limit, as the telemetry scenario measured. Batches of 20 keep each
# device at 8 requests a second, below its limit.
SCALING_RATE, SCALING_BATCH = 2080, 20
WATCHED = (
    ("windops-application", "windops-telemetry"),
    ("windops-system", "windops-gateway"),
    ("windops-data", "windops-postgres"),
    ("windops-application", "windops-fault-detection"),
)


def kubectl(*arguments: str, namespace: str = APPLICATION, stdin: str | None = None,
            check: bool = True) -> str:  # fmt: skip
    done = subprocess.run(
        ["kubectl", "--context", KUBE_CONTEXT, f"--namespace={namespace}", *arguments],
        input=stdin, capture_output=True, text=True, check=False,
    )  # fmt: skip
    if check and done.returncode != 0:
        raise RuntimeError(f"kubectl {' '.join(arguments[:3])}: {done.stderr.strip()}")
    return done.stdout


def node_load() -> float:
    done = subprocess.run(
        ["minikube", "-p", KUBE_CONTEXT, "ssh", "--", "cat", "/proc/loadavg"],
        capture_output=True, text=True, check=False, stdin=subprocess.DEVNULL,
    )  # fmt: skip
    try:
        return float(done.stdout.split()[0])
    except (IndexError, ValueError):
        return -1.0


class Watcher:
    """Samples the hot path's CPU and memory, the node's, and the busiest pods, every 15 seconds."""

    def __init__(self) -> None:
        self.samples: list[dict[str, Any]] = []
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        while not self._stop.wait(15):
            sample: dict[str, Any] = {"at": time.time(), "node_load": node_load(), "pods": {}}
            for namespace, name in WATCHED:
                out = kubectl("top", "pods", f"--selector=app.kubernetes.io/name={name}",
                              "--no-headers", namespace=namespace, check=False)  # fmt: skip
                for line in out.splitlines():
                    pod, cpu, memory = line.split()[:3]
                    sample["pods"][pod] = {"workload": name, "cpu_m": int(cpu.rstrip("m")),
                                           "memory_mi": int(memory.rstrip("Mi"))}  # fmt: skip
            node = kubectl("top", "node", "--no-headers", check=False).split()
            if len(node) >= 3:
                sample["node_cpu_m"] = int(node[1].rstrip("m"))
            busiest = kubectl("top", "pods", "--all-namespaces", "--no-headers",
                              "--sort-by=cpu", check=False).splitlines()[:8]  # fmt: skip
            rows = [line.split() for line in busiest]
            sample["busiest"] = {
                f"{r[0]}/{r[1]}": int(r[2].rstrip("m")) for r in rows if len(r) >= 3
            }
            self.samples.append(sample)

    def __enter__(self) -> "Watcher":
        self._thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        self._stop.set()
        self._thread.join(timeout=60)

    def during(self, ended: float, seconds: float) -> dict[str, Any]:
        """The highest figures seen while a step ran: each workload's CPU summed over its pods."""
        inside = [s for s in self.samples if ended - seconds <= s["at"] <= ended + 5]
        peak: dict[str, dict[str, int]] = {}
        each: dict[str, int] = {}
        busiest: dict[str, int] = {}
        for sample in inside:
            totals: dict[str, dict[str, int]] = {}
            for pod, use in sample["pods"].items():
                each[pod] = max(each.get(pod, 0), use["cpu_m"])
                total = totals.setdefault(use["workload"], {"cpu_m": 0, "memory_mi": 0, "pods": 0})
                total["cpu_m"] += use["cpu_m"]
                total["memory_mi"] += use["memory_mi"]
                total["pods"] += 1
            for workload, total in totals.items():
                seen = peak.setdefault(workload, {"cpu_m": 0, "memory_mi": 0, "pods": 0})
                for key in seen:
                    seen[key] = max(seen[key], total[key])
            for pod, cpu in sample.get("busiest", {}).items():
                busiest[pod] = max(busiest.get(pod, 0), cpu)
        loads = [s["node_load"] for s in inside if s["node_load"] >= 0]
        cpus = [s["node_cpu_m"] for s in inside if "node_cpu_m" in s]
        top = dict(sorted(busiest.items(), key=lambda item: -item[1])[:8])
        return {"peak_node_load": max(loads, default=-1.0), "peak_node_cpu_m": max(cpus, default=0),
                "peak_pods": peak, "peak_cpu_m_by_pod": each, "busiest_pods": top}  # fmt: skip


def settle(below: float = 10.0, longest: float = 600.0) -> None:
    """Wait for the node to calm down, so one run does not inherit the last one's load."""
    deadline = time.monotonic() + longest
    while (load := node_load()) > below and time.monotonic() < deadline:
        print(f"  waiting for the node to settle: load {load}", flush=True)
        time.sleep(30)


def job_manifest(steps: str, seconds: int, batch: int = 10) -> str:
    return f"""
apiVersion: batch/v1
kind: Job
metadata:
  name: {JOB}
  namespace: {APPLICATION}
  labels:
    app.kubernetes.io/name: windops-simulator
    app.kubernetes.io/component: load-test
    app.kubernetes.io/part-of: windops
spec:
  backoffLimit: 0
  activeDeadlineSeconds: 1800
  template:
    metadata:
      labels:
        # The simulator's own network policy: DNS and the gateway, nothing else (ADR 0047).
        app.kubernetes.io/name: windops-simulator
        app.kubernetes.io/component: load-test
        app.kubernetes.io/part-of: windops
    spec:
      restartPolicy: Never
      automountServiceAccountToken: false
      securityContext:
        runAsNonRoot: true
        runAsUser: 10001
        runAsGroup: 10001
        # The device credentials are readable by this group only.
        fsGroup: 10001
        seccompProfile: {{type: RuntimeDefault}}
      containers:
        - name: load
          image: localhost:5000/windops-simulator:local
          imagePullPolicy: IfNotPresent
          command: ["python", "-I", "/load/ingest_runner.py", "--steps", "{steps}",
                    "--seconds", "{seconds}", "--threads", "32", "--batch", "{batch}"]
          envFrom:
            - configMapRef: {{name: windops-settings}}
          env:
            - {{name: WINDOPS_TLS_DIR, value: /var/run/windops/tls}}
            - {{name: WINDOPS_SIMULATOR_TOKENS_DIR, value: /var/run/windops/devices}}
          resources:
            requests: {{cpu: 100m, memory: 128Mi}}
            limits: {{cpu: "1", memory: 512Mi}}
          securityContext:
            allowPrivilegeEscalation: false
            readOnlyRootFilesystem: true
            capabilities: {{drop: [ALL]}}
          volumeMounts:
            - {{name: runner, mountPath: /load, readOnly: true}}
            - {{name: tls, mountPath: /var/run/windops/tls, readOnly: true}}
            - {{name: devices, mountPath: /var/run/windops/devices, readOnly: true}}
      volumes:
        - name: runner
          configMap: {{name: {JOB}}}
        - name: tls
          secret: {{secretName: windops-simulator-tls, defaultMode: 0440}}
        - name: devices
          secret: {{secretName: windops-simulator-devices, defaultMode: 0440}}
"""


def run_ingest(
    steps: tuple[int, ...], seconds: int, watcher: Watcher, batch: int = 10
) -> list[dict[str, Any]]:
    """Run the runner in the cluster, and return each step's result with the watcher's peaks."""
    kubectl("delete", "job", JOB, "--ignore-not-found", "--wait=true")
    kubectl("delete", "configmap", JOB, "--ignore-not-found")
    kubectl("create", "configmap", JOB, f"--from-file=ingest_runner.py={RUNNER}")
    try:
        manifest = job_manifest(",".join(map(str, steps)), seconds, batch)
        kubectl("apply", "--filename=-", stdin=manifest)
        deadline = time.monotonic() + len(steps) * (seconds + 120) + 180
        while time.monotonic() < deadline:
            state = json.loads(kubectl("get", "job", JOB, "--output=json"))["status"]
            if state.get("succeeded") or state.get("failed"):
                break
            time.sleep(10)
        else:
            raise RuntimeError("The load runner did not finish in time")
        lines = kubectl("logs", f"job/{JOB}").splitlines()
    finally:
        kubectl("delete", "job", JOB, "--ignore-not-found", "--wait=false", check=False)
        kubectl("delete", "configmap", JOB, "--ignore-not-found", check=False)
    results = []
    for line in lines:
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if "error" in item:
            raise RuntimeError(item["error"])
        if "target_samples_per_second" in item:
            ended = datetime.fromisoformat(item["started_at"]).timestamp()
            item.update(watcher.during(ended, float(item["seconds"])))
        results.append(item)
    if not results:
        raise RuntimeError("The load runner gave no results:\n" + "\n".join(lines[-15:]))
    return results


def show(results: list[dict[str, Any]]) -> None:
    print(f"{'target/s':>9} {'achieved/s':>10} {'req/s':>6} {'ok':>6} {'p50':>7} {'p95':>7} "
          f"{'p99':>7} {'telemetry':>10} {'gateway':>8} {'node':>5}")  # fmt: skip
    for r in results:
        if "target_samples_per_second" not in r:
            print(f"  {r}")
            continue
        pods = r.get("peak_pods", {})
        telemetry = pods.get("windops-telemetry", {})
        print(
            f"{r['target_samples_per_second']:>9} {r['achieved_samples_per_second']:>10} "
            f"{r['requests_per_second']:>6} {r['ok']:>3}/{r['requests']:<3} "
            f"{r['p50_ms']:>6.0f}m {r['p95_ms']:>6.0f}m {r['p99_ms']:>6.0f}m "
            f"{telemetry.get('cpu_m', 0):>6}m x{telemetry.get('pods', 0)} "
            f"{pods.get('windops-gateway', {}).get('cpu_m', 0):>7}m {r['peak_node_load']:>5.1f}",
            flush=True,
        )


def record(scenario: str, body: dict[str, Any]) -> None:
    RESULTS.mkdir(parents=True, exist_ok=True)
    body = {
        "scenario": scenario,
        "measured_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "machine": f"{platform.system()} {platform.machine()}, Minikube profile 6 CPUs, 10 GB",
        **body,
    }
    (RESULTS / f"{scenario}.json").write_text(json.dumps(body, indent=2) + "\n")
    print(f"Recorded docs/load-tests/results/{scenario}.json")


def scenario_telemetry() -> None:
    with Watcher() as watcher:
        results = run_ingest(TELEMETRY_STEPS, STEP_SECONDS, watcher)
    show(results)
    steps = [r for r in results if "target_samples_per_second" in r]
    lost = [r for r in steps if r["ok"] == r["requests"] and
            r["accepted_samples"] != r["requests"] * r["batch"]]  # fmt: skip
    if not steps or lost:
        raise RuntimeError(f"Samples answered as accepted were not all counted: {lost}")
    record("telemetry", {"steps": results})


def replicas(namespace: str = APPLICATION) -> dict[str, int]:
    found = json.loads(kubectl("get", "deployments", "--output=json", namespace=namespace))
    return {d["metadata"]["name"]: d["spec"]["replicas"] for d in found["items"]}


def scale_telemetry(count: int) -> None:
    kubectl("scale", "deployment/windops-telemetry", f"--replicas={count}")
    kubectl("rollout", "status", "deployment/windops-telemetry", "--timeout=240s")
    # The gateway checks each upstream's health every two seconds before sending to it.
    time.sleep(20)


def scenario_scaling() -> None:
    before = replicas()
    compared: dict[str, Any] = {}
    try:
        for count in (1, 2):
            scale_telemetry(count)
            settle()
            with Watcher() as watcher:
                (result, *_) = run_ingest((SCALING_RATE,), 90, watcher, SCALING_BATCH)
            compared[f"telemetry_replicas_{count}"] = result
            show([result])
            busy = {pod: cpu for pod, cpu in result.get("peak_cpu_m_by_pod", {}).items()
                    if pod.startswith("windops-telemetry-")}  # fmt: skip
            print(f"  Telemetry pods' peak CPU: {busy}", flush=True)
            if count == 2 and not (len(busy) == 2 and all(cpu > 100 for cpu in busy.values())):
                raise RuntimeError(f"The gateway did not spread ingestion over both: {busy}")
    finally:
        scale_telemetry(1)
    after = replicas()
    others_moved = {n: (before[n], after.get(n)) for n in before
                    if n != "windops-telemetry" and before[n] != after.get(n)}  # fmt: skip
    if others_moved:
        raise RuntimeError(f"Other services changed replicas: {others_moved}")
    print("Only the Telemetry Service changed replicas; every other service stayed as it was")
    record("scaling", {"rate_samples_per_second": SCALING_RATE, "batch": SCALING_BATCH,
                       **compared})  # fmt: skip


# ---- Through the gateway, as people and devices call it -------------------------------------

INVESTIGATIONS = 4
NO_TURBINE = "load-test-no-such-turbine"


def percentiles(values: list[float]) -> dict[str, float]:
    ordered = sorted(values)

    def at(share: float) -> float:
        return round(ordered[min(len(ordered) - 1, int(share * len(ordered)))] * 1000, 1)

    return {"p50_ms": at(0.5), "p95_ms": at(0.95), "max_ms": round(ordered[-1] * 1000, 1)}


def burst(send: Any, count: int, threads: int = 16) -> list[tuple[float, int, float]]:
    """`count` calls at once over `threads`: when each was answered, its status and latency."""
    lock, cursor, answers = threading.Lock(), [0], []

    def work() -> None:
        while True:
            with lock:
                index = cursor[0]
                cursor[0] += 1
            if index >= count:
                return
            began = time.monotonic()
            status = send(index)
            with lock:
                answers.append((time.time(), status, time.monotonic() - began))

    workers = [threading.Thread(target=work) for _ in range(threads)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join()
    return answers


def fresh_window() -> None:
    """Start at the top of a minute, so a burst falls in one of the limiters' fixed windows."""
    time.sleep((62 - time.time() % 60) % 60)


def limit_held(name: str, answers: list[tuple[float, int, float]], limit: int,
               allowed: set[int]) -> dict[str, Any]:  # fmt: skip
    windows: dict[int, int] = {}
    for at, status, _ in answers:
        if status in allowed:
            windows[int(at // 60)] = windows.get(int(at // 60), 0) + 1
    refused = [taken for _, status, taken in answers if status == 429]
    through = max(windows.values(), default=0)
    if through > limit or not refused:
        raise RuntimeError(f"{name}: {through} let through in a minute, {len(refused)} refused")
    p95 = percentiles(refused)["p95_ms"]
    print(f"ok - {name}: {through} of {len(answers)} let through in a minute, the limit {limit}; "
          f"{len(refused)} refused, p95 {p95} ms", flush=True)  # fmt: skip
    return {
        "sent": len(answers),
        "let_through_in_a_minute": through,
        "limit": limit,
        "refused": len(refused),
        "refused_latency": percentiles(refused),
    }


def scenario_gateway() -> None:
    import httpx

    from scripts.checks.agents.progress import API, Operator
    from scripts.checks.fleet.telemetry import INGEST, device_token
    from scripts.checks.identity.identity import Realm
    from scripts.lib.tls_client import trust_cluster_ca
    from scripts.setup.identity_seed import keycloak_public

    trust_cluster_ca()
    results: dict[str, Any] = {}
    with keycloak_public() as public, httpx.Client(timeout=15) as client:
        operator = Operator(Realm(public), "north-sea")
        device = device_token("north-sea", "dogger-east-t01")

        def ingest(_: int) -> int:
            empty: dict[str, list[Any]] = {"samples": []}
            headers = {"Authorization": f"Bearer {device}"}
            return client.post(INGEST, json=empty, headers=headers).status_code

        def me(_: int) -> int:
            return client.get(f"{API}/me", headers=operator.headers()).status_code

        def investigate(index: int) -> int:
            # No such turbine, so nothing is opened, but each call still counts against the limit.
            body = {"turbine_id": NO_TURBINE, "title": "Load test", "severity": "low"}
            headers = operator.headers(**{"Idempotency-Key": f"load-{time.time_ns()}-{index}"})
            return client.post(f"{API}/investigations", json=body, headers=headers).status_code

        fresh_window()
        # The simulator sends for this device too, a few times a minute: well inside the limit.
        results["device"] = limit_held("A device, 600 a minute", burst(ingest, 700), 600, {200})
        fresh_window()
        results["user"] = limit_held("A person, 120 a minute", burst(me, 150), 120, {200})
        fresh_window()
        results["investigation_creation"] = limit_held(
            "Opening investigations, 10 a minute", burst(investigate, 14, threads=4), 10,
            {201, 202, 404},
        )  # fmt: skip
    record("gateway", results)


def scenario_investigations() -> None:
    import httpx

    from scripts.checks.agents.progress import API, Operator
    from scripts.checks.agents.tools import TURBINE, Cases
    from scripts.checks.fleet.asset import signing_key
    from scripts.checks.identity.identity import Realm
    from scripts.lib.tls_client import trust_cluster_ca
    from scripts.setup.identity_seed import keycloak_public

    trust_cluster_ca()
    before = replicas()
    compared: dict[str, Any] = {}
    cases = Cases(signing_key())
    try:
        with keycloak_public() as public, httpx.Client(timeout=20) as client:
            operator = Operator(Realm(public), "north-sea")
            for workers in (1, 2):
                kubectl("scale", "deployment/windops-agent-runtime", f"--replicas={workers}")
                kubectl("rollout", "status", "deployment/windops-agent-runtime", "--timeout=240s")
                settle()
                fresh_window()
                began = time.monotonic()
                opened, took = [], []
                for index in range(INVESTIGATIONS):
                    body = {"turbine_id": TURBINE, "title": f"Load test {workers}-{index}",
                            "severity": "low"}  # fmt: skip
                    headers = operator.headers(
                        **{"Idempotency-Key": f"load-{int(began * 1000)}-{index}"}
                    )
                    sent = time.monotonic()
                    answer = client.post(f"{API}/investigations", json=body, headers=headers)
                    took.append(time.monotonic() - sent)
                    if answer.status_code != 202:
                        raise RuntimeError(f"Opening answered {answer.status_code}")
                    opened.append(answer.json()["case_id"])
                cases.opened.extend(opened)
                done: dict[str, float] = {}
                deadline = time.monotonic() + 900
                while len(done) < len(opened) and time.monotonic() < deadline:
                    for case_id in opened:
                        if case_id in done:
                            continue
                        found = client.get(f"{API}/investigations/{case_id}",
                                           headers=operator.headers()).json()  # fmt: skip
                        if found["investigation_status"] in ("completed", "ended", "not_started"):
                            done[case_id] = time.monotonic() - began
                            if found["investigation_status"] != "completed":
                                raise RuntimeError(f"{case_id}: {found['investigation_status']}")
                    time.sleep(3)
                if len(done) < len(opened):
                    raise RuntimeError("Not every investigation finished within 15 minutes")
                times = sorted(done.values())
                compared[f"runtime_replicas_{workers}"] = {
                    "investigations": len(opened), "opened": percentiles(took),
                    "first_done_s": round(times[0], 1), "all_done_s": round(times[-1], 1),
                }  # fmt: skip
                print(f"ok - {len(opened)} investigations with {workers} runtime replica(s): case "
                      f"IDs in p95 {percentiles(took)['p95_ms']} ms, the first done in "
                      f"{times[0]:.0f} s, all in {times[-1]:.0f} s", flush=True)  # fmt: skip
    finally:
        kubectl("scale", "deployment/windops-agent-runtime", "--replicas=1", check=False)
        cases.close()
    after = replicas()
    moved = {n for n in before if n != "windops-agent-runtime" and before[n] != after.get(n)}
    if moved:
        raise RuntimeError(f"Other services changed replicas: {moved}")
    record("investigations", compared)


SCENARIOS = {
    "telemetry": scenario_telemetry,
    "scaling": scenario_scaling,
    "gateway": scenario_gateway,
    "investigations": scenario_investigations,
}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario", choices=["all", *SCENARIOS], default="all")
    chosen = parser.parse_args().scenario
    # The same calm the gates wait for (scripts/checks/gates/phase_10.py).
    if (load := node_load()) > CALM_LOAD:
        print(f"The node's load is {load}: let it settle below {CALM_LOAD:g} first",
              file=sys.stderr)  # fmt: skip
        return 1
    try:
        for name, scenario in SCENARIOS.items():
            if chosen in ("all", name):
                print(f"== {name}", flush=True)
                scenario()
    except (RuntimeError, OSError, subprocess.CalledProcessError) as error:
        print(f"{type(error).__name__}: {error}", file=sys.stderr)
        return 1
    print("Load tests finished")
    return 0


if __name__ == "__main__":
    sys.exit(main())
