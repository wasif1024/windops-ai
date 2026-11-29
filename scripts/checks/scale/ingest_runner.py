"""Send device samples through the gateway at set rates, from inside the cluster (M13.5).

Run by `make load-test` as a Job beside the simulator, with its device credentials and its CA, so
the load arrives exactly as devices send it: gateway, device route, Telemetry Service. Only the
standard library and the simulator's own package are used, which its image already holds.

    python ingest_runner.py --steps 13,65,130 --seconds 45 --batch 10 --threads 16

For each step it sends batches of `--batch` samples at `rate / batch` requests a second, spread over
every demo device, and prints one JSON line: what was asked, what was accepted, the statuses and
the latency percentiles. It stops early when a step fails more than 5% of its requests or its p95
passes 3 seconds, so it never drives the node past what it can recover from.
"""

import argparse
import json
import os
import sys
import threading
import time
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from windops_simulator.fleet import DEMO_TURBINES
from windops_simulator.simulator import Simulator
from windops_simulator.stream import HttpsTransport, load_tokens

SOURCE = "load-test"
STOP_ERROR_SHARE, STOP_P95_SECONDS = 0.05, 3.0


def percentile(values: list[float], share: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(share * len(ordered)))]


def batches(rate: int, seconds: int, batch: int, devices: list[tuple[str, str]]) -> list[bytes]:
    """Every request's body for one step, each a batch from one device, timed up to now."""
    requests = max(1, rate * seconds // batch)
    per_device = -(-requests // len(devices))
    specs = {spec.turbine_id: spec for spec in DEMO_TURBINES}
    start = datetime.now(UTC).replace(microsecond=0) - timedelta(seconds=per_device * batch)
    bodies: dict[str, list[bytes]] = {}
    # Each device counts on from a fresh start, as a device does after a restart: the Telemetry
    # Service takes the jump from the simulator's count as a restart, not missing samples.
    base = int(time.time())
    for _, turbine in devices:
        simulator = Simulator(base % 100_000, (specs[turbine],), start)
        sequence = base
        made = []
        for _ in range(per_device):
            samples = []
            for _ in range(batch):
                sample = dict(simulator.step(1.0)[0].as_dict())
                sequence += 1
                sample["sequence"], sample["source"] = sequence, SOURCE
                samples.append(sample)
            made.append(json.dumps({"samples": samples}).encode())
        bodies[turbine] = made
    # Round robin over the devices, so each stays far below its own limit.
    return [bodies[devices[i % len(devices)][1]][i // len(devices)] for i in range(requests)]


def run_step(url: str, ca: Path, tokens: dict[tuple[str, str], str], rate: int, seconds: int,
             batch: int, threads: int) -> dict[str, Any]:  # fmt: skip
    devices = sorted(tokens)
    bodies = batches(rate, seconds, batch, devices)
    interval = batch / rate
    lock, cursor = threading.Lock(), [0]
    latencies: list[float] = []
    statuses: Counter[str] = Counter()
    accepted = [0]
    began = time.monotonic()

    def work() -> None:
        transport = HttpsTransport(url, ca, timeout=15.0)
        try:
            while True:
                with lock:
                    index = cursor[0]
                    cursor[0] += 1
                if index >= len(bodies):
                    return
                due = began + index * interval
                wait = due - time.monotonic()
                if wait > 0:
                    time.sleep(wait)
                token = tokens[devices[index % len(devices)]]
                sent = time.monotonic()
                try:
                    answer = transport.post(token, bodies[index])
                    status = str(answer.status)
                    taken = int(answer.body.get("accepted", 0)) if answer.status < 300 else 0
                except OSError:
                    status, taken = "error", 0
                took = time.monotonic() - sent
                with lock:
                    latencies.append(took)
                    statuses[status] += 1
                    accepted[0] += taken
        finally:
            transport.close()

    workers = [threading.Thread(target=work, daemon=True) for _ in range(threads)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join()
    elapsed = time.monotonic() - began
    ok = sum(n for s, n in statuses.items() if s.startswith("2"))
    return {
        "target_samples_per_second": rate,
        "batch": batch,
        "seconds": round(elapsed, 1),
        "requests": len(bodies),
        "ok": ok,
        "statuses": dict(statuses),
        "accepted_samples": accepted[0],
        "achieved_samples_per_second": round(accepted[0] / elapsed, 1),
        "requests_per_second": round(len(bodies) / elapsed, 1),
        "p50_ms": round(percentile(latencies, 0.50) * 1000, 1),
        "p95_ms": round(percentile(latencies, 0.95) * 1000, 1),
        "p99_ms": round(percentile(latencies, 0.99) * 1000, 1),
        "max_ms": round(max(latencies, default=0) * 1000, 1),
        "started_at": datetime.now(UTC).isoformat(),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--steps", required=True, help="Samples a second, comma separated")
    parser.add_argument("--seconds", type=int, default=45)
    parser.add_argument("--batch", type=int, default=10)
    parser.add_argument("--threads", type=int, default=16)
    arguments = parser.parse_args()
    url = os.environ["WINDOPS_INGEST_URL"]
    ca = Path(os.environ.get("WINDOPS_TLS_DIR", "/var/run/windops/tls")) / "ca.crt"
    tokens = load_tokens(Path(os.environ.get("WINDOPS_SIMULATOR_TOKENS_DIR",
                                             "/var/run/windops/devices")))  # fmt: skip
    if not tokens:
        print(json.dumps({"error": "No device credentials are mounted"}), flush=True)
        return 1
    for rate in (int(step) for step in arguments.steps.split(",")):
        result = run_step(url, ca, tokens, rate, arguments.seconds, arguments.batch,
                          arguments.threads)  # fmt: skip
        result["devices"] = len(tokens)
        print(json.dumps(result), flush=True)
        requests = int(result["requests"])
        failed = requests - int(result["ok"])
        if (
            failed > requests * STOP_ERROR_SHARE
            or float(result["p95_ms"]) > STOP_P95_SECONDS * 1000
        ):
            print(json.dumps({"stopped": f"after {rate} samples a second"}), flush=True)
            break
    return 0


if __name__ == "__main__":
    sys.exit(main())
