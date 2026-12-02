#!/usr/bin/env python3
"""Check the Phase 13 exit gate on the real local cluster.

SRS section 12: all breaker tests pass, services scale independently, and capacity is documented.

- **Breakers:** `make chaos` injects every SRS 7.7 fault, breakers and bulkheads among them, and
  checks the defined behavior.
- **Scaling:** `make autoscaling-check` spreads calls across replicas and adds one under load, and
  the load test's scaling scenario scales Telemetry alone and checks no other service moved.
- **Capacity:** the record's tests check every manifest against what was measured.

Around them run the checks for the rest of the phase: network policies and egress switches, the
gateway's limits, alert routing, and the paths the new images change. Every check runs, so one
failure does not hide another. It spends nothing on Claude.

Run it after `make images` and a restart, so every service runs the phase's code. Unlike the
Phase 10 to 12 gates, it leaves the observability stack running: the alerts need it, and M13.6
ended the CPU starvation that pausing it worked around. Name checks to run only those:
`uv run python -m scripts.checks.gates.phase_13 alerts-check`.
"""

import subprocess
import sys
import tempfile
import time
from pathlib import Path

from scripts.checks.gates.phase_10 import REPOSITORY, calm

# (make target and its settings, what it proves for the gate)
CHECKS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("chaos",), "every SRS 7.7 fault injected, breakers and bulkheads behaving as defined"),
    (("cluster-check",), "default-deny network policy, and a Cilium allow that lets one client in"),
    (("egress-check",), "each tenant's egress switches, and what stops when one is off"),
    (("autoscaling-check",), "calls spread across replicas, and an autoscaler adds one under load"),
    (("load-test", "SCENARIO=scaling"), "Telemetry scaled alone takes more, and no other moves"),
    (("load-test", "SCENARIO=gateway"), "every SRS 7.5 limit holds under concurrent bursts"),
    (("alerts-check",), "every SRS 10.3 alert loaded, routed by owner and severity, end to end"),
    (("telemetry-check",), "ingestion through the gateway, on the rebuilt services"),
    (("bff-check",), "a real sign-in through the gateway, and Web BFF's routes"),
    (("progress-check",), "a rehearsed investigation, streamed, on the rebuilt services"),
)  # fmt: skip
# The capacity record and the phase's manifests, checked against what was measured.
RECORD_TESTS = (
    "tests/test_capacity.py", "tests/test_autoscaling.py", "tests/test_network_policies.py",
    "tests/test_alerts.py",
)  # fmt: skip


def run(target: tuple[str, ...], logs: Path) -> tuple[bool, int, Path]:
    """As the Phase 10 gate runs a check, with a log of its own for each of its settings."""
    log = logs / ("-".join(part.replace("=", "-").lower() for part in target) + ".log")
    started = time.monotonic()
    with log.open("w") as output:
        result = subprocess.run(
            ["make", "--no-print-directory", *target],
            cwd=REPOSITORY, stdout=output, stderr=subprocess.STDOUT, check=False,
        )  # fmt: skip
    return result.returncode == 0, int(time.monotonic() - started), log


def check_record(logs: Path) -> tuple[bool, int, Path]:
    log = logs / "capacity-record.log"
    started = time.monotonic()
    with log.open("w") as output:
        result = subprocess.run(
            ["uv", "run", "pytest", "-q", "-p", "no:cacheprovider", *RECORD_TESTS],
            cwd=REPOSITORY, stdout=output, stderr=subprocess.STDOUT, check=False,
        )  # fmt: skip
    return result.returncode == 0, int(time.monotonic() - started), log


def main(only: list[str]) -> int:
    names = {target[0] for target, _ in CHECKS} | {"capacity-record"}
    unknown = set(only) - names
    if unknown:
        print(f"Not a gate check: {', '.join(sorted(unknown))}", file=sys.stderr)
        return 2
    logs = Path(tempfile.mkdtemp(prefix="windops-phase-13-gate-"))
    print(f"Logs: {logs}", flush=True)
    failed: list[str] = []
    started = time.monotonic()
    if not only or "capacity-record" in only:
        passed, seconds, log = check_record(logs)
        label = "capacity-record"
        proves = "every manifest sized from the measured record, and the phase's generated files"
        print(f"{'ok' if passed else 'not ok'} - {label} ({seconds} s): {proves}"
              + ("" if passed else f". See {log}"), flush=True)  # fmt: skip
        if not passed:
            failed.append(label)
    for target, proves in CHECKS:
        if only and target[0] not in only:
            continue
        # make chaos runs in-process: nothing on the cluster to wait for.
        note = "" if target[0] == "chaos" else calm()
        passed, seconds, log = run(target, logs)
        label = " ".join(target)
        if passed:
            print(f"ok - {label}{note} ({seconds} s): {proves}", flush=True)
        else:
            print(f"not ok - {label}{note} ({seconds} s): {proves}. See {log}", flush=True)
            failed.append(label)
    minutes = int((time.monotonic() - started) // 60)
    if failed:
        print(f"Phase 13 exit gate failed in {minutes} minutes: {', '.join(failed)}",
              file=sys.stderr)  # fmt: skip
        return 1
    print(f"Phase 13 exit gate passed in {minutes} minutes: all {len(CHECKS) + 1} checks")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
