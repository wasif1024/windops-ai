#!/usr/bin/env python3
"""Final acceptance: every SRS 13.1 criterion, proved again on the cluster (M14.7).

SRS section 13: the platform is accepted when the full fault-to-verification flow runs on
Minikube and every Section 10.7 gate passes. Each criterion names the checks that prove it, and
each check runs once, however many criteria it proves. Repository tests prove the criteria that
are about the code itself. Then:

- `make full-flow-check`: a fault to verification, with 0 approval bypasses;
- `make eval`: the SRS 10.7 gates a rehearsal can decide, on the held-out scenarios.

It spends nothing on Claude. Two SRS 10.7 gates, critical safety escalation and task success,
can only be judged on Claude: that run is separate, and needs the project owner's approval
(docs/phases/final-acceptance.md). Some checks spend a few Tavily searches and LangSmith traces.

About three and a half hours. Run it on a calm cluster, after `make seed-demo`. Name criteria to
run only theirs: `uv run python -m scripts.checks.gates.acceptance 9 13`.
"""

import json
import re
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

from scripts.checks.gates.phase_10 import REPOSITORY, calm
from scripts.lib.settings import KUBE_CONTEXT


@dataclass(frozen=True)
class Criterion:
    number: int
    text: str
    checks: tuple[tuple[str, ...], ...] = ()
    tests: tuple[str, ...] = ()
    # What only a paid Claude run can prove, if anything.
    pending: str = ""
    extra: tuple[str, ...] = field(default=())


# SRS 13.1, word for word, each with what proves it.
CRITERIA = (
    Criterion(1, "A user can authenticate and reach only tenant-authorized features.",
              (("identity-check",), ("route-sweep",))),
    Criterion(2, "Administrators can manage users, roles and permissions, with MFA enforced.",
              (("identity-service-check",), ("admin-api-check",), ("mfa-check",))),
    Criterion(3, "Synthetic telemetry triggers deterministic detection and one deduplicated case.",
              (("fault-case-check",),)),
    Criterion(4, "Claude-powered supervisor and specialist agents produce a validated, cited "
                 "investigation report.",
              (("phase-8-gate", "MODE=stand_in"),),
              pending="The same gate on Claude itself: make phase-8-gate MODE=claude SPEND=yes"),
    Criterion(5, "Agents use approved Tavily and MCP tools and report provenance and freshness.",
              (("citation-check",), ("research-check",), ("agent-tools-check",))),
    Criterion(6, "Selected analysis runs through the LangSmith Sandbox adapter with bounded "
                 "permissions.",
              (("sandbox-check",),)),
    Criterion(7, "Policy and Production Impact services supply every authoritative threshold and "
                 "calculation.",
              (("policy-check",), ("impact-check",), ("boundary-check",))),
    Criterion(8, "LangSmith captures agent, model and tool activity, and experiments run on "
                 "project datasets.",
              (("trace-check",), ("scenarios",))),
    Criterion(9, "Container logs, distributed traces, metrics, dashboards and alerts are available "
                 "locally.",
              (("observability-check",), ("alerts-check",), ("runbooks-check",))),
    Criterion(10, "An eligible human can approve a draft, while agents and ineligible users are "
                  "denied.",
              (("approval-check",), ("agent-denial-check",))),
    Criterion(11, "A stale or superseded proposal cannot be approved.", (("stale-check",),)),
    Criterion(12, "Post-maintenance verification reports its outcome to a human.",
              (("verification-check",),)),
    Criterion(13, "All 23 services, the frontend and all MCP servers run as separate workloads on "
                  "Minikube.",
              (("smoke-test",),), ("tests/test_service_map.py",), extra=("workloads",)),
    Criterion(14, "All synchronous service-to-service calls use gRPC, or have an approved "
                  "exception record.",
              (), ("tests/test_grpc_only.py", "tests/test_network_policies.py")),
    Criterion(15, "Every Section 7.7 breaker and fallback passes its fault-injection test.",
              (("chaos",),)),
    Criterion(16, "Rate limits, CORS, audit, tenant isolation and security tests are demonstrated.",
              (("gateway-policy-check",), ("audit-check",), ("cross-tenant-check",),
               ("security-check",), ("pentest",), ("gateway-check",))),
)  # fmt: skip
# SRS 13: the full flow, and the SRS 10.7 gates a rehearsal can decide.
SECTION_13 = (("full-flow-check",), ("eval",))


def srs_services() -> set[str]:
    """The SRS 7.2 services, as the Deployments that run them."""
    srs = (REPOSITORY / "docs" / "srs.md").read_text()
    table = srs[srs.index("### 7.2 Services") : srs.index("### 7.3")]
    names = [n.removesuffix(" (new)") for n in re.findall(r"^\| ([^|]+?) \|", table, re.MULTILINE)]
    named = {"API Gateway": "gateway", "Web BFF": "web-bff"}
    return {
        f"windops-{named.get(n, n.lower().replace(' ', '-'))}"
        for n in names
        if n != "Service" and set(n) - {"-"}
    }


def expected_workloads() -> set[str]:
    """Every SRS 7.2 service, the frontend and each MCP server."""
    servers = {
        f"windops-mcp-{p.name.removesuffix('-mcp')}" for p in REPOSITORY.glob("mcp-servers/*-mcp")
    }
    return srs_services() | servers | {"windops-frontend"}


def check_workloads(log: Path) -> bool:
    found = subprocess.run(
        ["kubectl", "--context", KUBE_CONTEXT, "get", "deployments", "--all-namespaces",
         "--output=json"],
        capture_output=True, text=True, check=False,
    )  # fmt: skip
    if found.returncode != 0:
        log.write_text(found.stderr)
        return False
    ready = {
        item["metadata"]["name"]
        for item in json.loads(found.stdout)["items"]
        if item["status"].get("readyReplicas", 0) >= 1
    }
    missing = sorted(expected_workloads() - ready)
    log.write_text(f"Expected {len(expected_workloads())}, missing or unready: {missing}\n")
    return not missing


def run(target: tuple[str, ...], logs: Path) -> tuple[bool, int, Path]:
    log = logs / ("-".join(part.replace("=", "-").lower() for part in target) + ".log")
    started = time.monotonic()
    with log.open("w") as output:
        result = subprocess.run(
            ["make", "--no-print-directory", *target],
            cwd=REPOSITORY, stdout=output, stderr=subprocess.STDOUT, check=False,
        )  # fmt: skip
    return result.returncode == 0, int(time.monotonic() - started), log


def run_tests(paths: tuple[str, ...], logs: Path) -> tuple[bool, int, Path]:
    log = logs / ("tests-" + "-".join(Path(p).stem for p in paths) + ".log")
    started = time.monotonic()
    with log.open("w") as output:
        result = subprocess.run(
            ["uv", "run", "pytest", "-q", "-p", "no:cacheprovider", *paths],
            cwd=REPOSITORY, stdout=output, stderr=subprocess.STDOUT, check=False,
        )  # fmt: skip
    return result.returncode == 0, int(time.monotonic() - started), log


def main(only: list[str]) -> int:
    chosen = [c for c in CRITERIA if not only or str(c.number) in only]
    logs = Path(tempfile.mkdtemp(prefix="windops-acceptance-"))
    print(f"Logs: {logs}", flush=True)
    results: dict[str, bool] = {}
    started = time.monotonic()

    def once(label: str, step: object) -> bool:
        if label not in results:
            note = "" if label in ("chaos", "workloads") or label.startswith("tests") else calm()
            passed, seconds, log = step()  # type: ignore[operator]
            results[label] = passed
            mark = "ok" if passed else "not ok"
            print(f"  {mark} - {label}{note} ({seconds} s)" + ("" if passed else f". See {log}"),
                  flush=True)  # fmt: skip
        return results[label]

    failed: list[str] = []
    for criterion in chosen:
        print(f"{criterion.number}. {criterion.text}", flush=True)
        outcomes = [once(" ".join(t), lambda t=t: run(t, logs)) for t in criterion.checks]
        if criterion.tests:
            label = "tests " + " ".join(criterion.tests)
            outcomes.append(once(label, lambda c=criterion: run_tests(c.tests, logs)))
        if "workloads" in criterion.extra:
            log = logs / "workloads.log"
            outcomes.append(once("workloads", lambda log=log: (check_workloads(log), 0, log)))
        if not all(outcomes):
            failed.append(str(criterion.number))
        if criterion.pending:
            print(f"  pending - {criterion.pending}", flush=True)
    if not only:
        print(
            "Section 13: the full flow, and the SRS 10.7 gates a rehearsal can decide", flush=True
        )
        for target in SECTION_13:
            if not once(" ".join(target), lambda t=target: run(t, logs)):
                failed.append(" ".join(target))
    (logs / "results.json").write_text(json.dumps(results, indent=2) + "\n")
    minutes = int((time.monotonic() - started) // 60)
    if failed:
        print(f"Acceptance failed in {minutes} minutes: {', '.join(failed)}", file=sys.stderr)
        return 1
    print(f"Accepted in {minutes} minutes: {len(chosen)} criteria, {len(results)} checks, "
          "with the Claude-judged gates pending")  # fmt: skip
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
