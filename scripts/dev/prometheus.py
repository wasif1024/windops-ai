#!/usr/bin/env python3
"""Ask the cluster's Prometheus, read-only, for the runbooks (M14.4).

make firing                                  the alerts firing or pending now, each with its runbook
make metric QUERY='windops_outbox_failed > 0'  a query's result, one line per series

It asks from inside the Prometheus pod, so nothing is forwarded, and only reads.
"""

import json
import os
import subprocess
import sys
from typing import Any
from urllib.parse import urlencode

from scripts.lib.settings import KUBE_CONTEXT

NAMESPACE = "windops-observability"
POD = "windops-prometheus-0"
CONTAINER = "prometheus"
API = "http://localhost:9090/api/v1"
# Labels every series carries, which say nothing about the problem.
NOISE = frozenset({"__name__", "instance", "job", "pod_template_hash", "service"})


class PrometheusError(RuntimeError):
    pass


def ask(path: str, form: dict[str, str] | None = None) -> Any:
    """Return the data of a Prometheus API answer."""
    command = [
        "kubectl", "--context", KUBE_CONTEXT, "exec", POD, f"--namespace={NAMESPACE}",
        f"--container={CONTAINER}", "--", "wget", "-qO-",
    ]  # fmt: skip
    if form is not None:
        command.append(f"--post-data={urlencode(form)}")
    command.append(f"{API}/{path}")
    result = subprocess.run(command, capture_output=True, text=True, timeout=60, check=False)
    if result.returncode != 0:
        raise PrometheusError(result.stderr.strip() or f"exit {result.returncode}")
    answer = json.loads(result.stdout)
    if answer.get("status") != "success":
        raise PrometheusError(answer.get("error", "no answer"))
    return answer["data"]


def labels(metric: dict[str, str]) -> str:
    return " ".join(f"{k}={v}" for k, v in sorted(metric.items()) if k not in NOISE)


def series_lines(data: dict[str, Any]) -> list[str]:
    """One line per series of an instant query, its value first."""
    if data["resultType"] == "scalar":
        return [str(data["result"][1])]
    return [
        f"{value[1]:>12}  {labels(item['metric'])}"
        for item in data["result"]
        for value in [item["value"]]
    ]


def alert_lines(alerts: list[dict[str, Any]]) -> list[str]:
    """One block per alert firing or pending, firing first, then by name."""
    lines = []
    ordered = sorted(alerts, key=lambda a: (a["state"] != "firing", a["labels"]["alertname"]))
    for alert in ordered:
        found, notes = alert["labels"], alert.get("annotations", {})
        lines.append(
            f"{alert['state']:<8} {found['alertname']}  "
            f"severity={found.get('severity', '?')} owner={found.get('owner', 'platform')}"
        )
        lines.append(f"         {notes.get('summary', '')}")
        lines.append(f"         {notes.get('runbook_url', 'no runbook')}")
    return lines


def main(arguments: list[str] = sys.argv[1:]) -> int:
    mode = arguments[0] if arguments else ""
    try:
        if mode == "firing":
            alerts = ask("alerts")["alerts"]
            print("\n".join(alert_lines(alerts)) if alerts else "No alerts are firing or pending")
            return 0
        if mode == "metric":
            query = os.environ.get("QUERY", "") or " ".join(arguments[1:])
            if not query:
                print("Usage: make metric QUERY='up == 0'", file=sys.stderr)
                return 2
            lines = series_lines(ask("query", {"query": query}))
            print("\n".join(lines) if lines else "No series match")
            return 0
    except (PrometheusError, subprocess.TimeoutExpired, json.JSONDecodeError) as error:
        print(f"Could not ask Prometheus: {error}", file=sys.stderr)
        return 1
    print("Usage: python -m scripts.dev.prometheus firing | metric QUERY", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
