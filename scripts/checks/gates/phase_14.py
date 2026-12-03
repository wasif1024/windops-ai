#!/usr/bin/env python3
"""Check the Phase 14 exit gate on a freshly bootstrapped cluster.

SRS section 12: no critical findings remain, and a clean `make` bootstrap passes the smoke and
end-to-end tests.

- **Findings:** the register's test: no critical finding unresolved, and its tally true.
- **A clean bootstrap:** run it first, as SRS 11.4 sets it out, from no cluster at all:
  `make cluster-delete`, then `make cluster images secrets infra identity-seed migrate services
  seed-demo`. The gate does not delete the cluster itself: that destroys every piece of data in it.
- **Smoke and end-to-end:** `make smoke-test`, then `make full-flow-check`, from a fault to its
  verification, on what the bootstrap made.

Around them run the checks for the rest of the phase: signed images, backups restored, the
connection budget, runbooks, and the penetration test. Every check runs, so one failure does not
hide another. It spends nothing on Claude. Name checks to run only those:
`uv run python -m scripts.checks.gates.phase_14 smoke-test`.
"""

import subprocess
import sys
import tempfile
import time
from pathlib import Path

from scripts.checks.gates.phase_10 import REPOSITORY, calm
from scripts.checks.gates.phase_13 import run

# (make target and its settings, what it proves for the gate)
CHECKS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("smoke-test",), "health, a real login, gRPC, the demo cases, live data and alerts"),
    (("full-flow-check",), "a fault to its verification, end to end, with 0 approval bypasses"),
    (("signing-check",), "only signed images run, and unsigned or replaced ones are refused"),
    (("backup-check",), "every backup item restores identically, and damage is refused"),
    (("connections-check",), "each PostgreSQL login held to its share of the budget"),
    (("runbooks-check",), "every alert's runbook, and the checks in each, on the cluster"),
    (("pentest",), "the edge and the services attacked as an outsider and an operator"),
)  # fmt: skip
# The findings register, and what the phase keeps true in the repository.
RECORD_TESTS = (
    "tests/test_findings.py", "tests/test_governance_pack.py", "tests/test_acceptance.py",
    "tests/test_runbooks.py",
)  # fmt: skip


def check_record(logs: Path) -> tuple[bool, int, Path]:
    log = logs / "findings.log"
    started = time.monotonic()
    paths = [p for p in RECORD_TESTS if (REPOSITORY / p).exists()]
    with log.open("w") as output:
        result = subprocess.run(
            ["uv", "run", "pytest", "-q", "-p", "no:cacheprovider", *paths],
            cwd=REPOSITORY, stdout=output, stderr=subprocess.STDOUT, check=False,
        )  # fmt: skip
    return result.returncode == 0, int(time.monotonic() - started), log


def main(only: list[str]) -> int:
    names = {target[0] for target, _ in CHECKS} | {"findings"}
    unknown = set(only) - names
    if unknown:
        print(f"Not a gate check: {', '.join(sorted(unknown))}", file=sys.stderr)
        return 2
    logs = Path(tempfile.mkdtemp(prefix="windops-phase-14-gate-"))
    print(f"Logs: {logs}", flush=True)
    failed: list[str] = []
    started = time.monotonic()
    if not only or "findings" in only:
        passed, seconds, log = check_record(logs)
        proves = "no critical finding unresolved, and the phase's records complete"
        print(f"{'ok' if passed else 'not ok'} - findings ({seconds} s): {proves}"
              + ("" if passed else f". See {log}"), flush=True)  # fmt: skip
        if not passed:
            failed.append("findings")
    for target, proves in CHECKS:
        if only and target[0] not in only:
            continue
        note = calm()
        passed, seconds, log = run(target, logs)
        label = " ".join(target)
        print(f"{'ok' if passed else 'not ok'} - {label}{note} ({seconds} s): {proves}"
              + ("" if passed else f". See {log}"), flush=True)  # fmt: skip
        if not passed:
            failed.append(label)
    minutes = int((time.monotonic() - started) // 60)
    if failed:
        print(f"Phase 14 exit gate failed in {minutes} minutes: {', '.join(failed)}",
              file=sys.stderr)  # fmt: skip
        return 1
    print(f"Phase 14 exit gate passed in {minutes} minutes: all {len(CHECKS) + 1} checks")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
