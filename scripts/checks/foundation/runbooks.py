#!/usr/bin/env python3
"""Prove the runbooks work on the cluster (M14.4).

- every alert Prometheus has loaded links to its runbook, as rules.yml says;
- every command under a runbook's **Check** runs, and succeeds.

Check commands only read: each must match READ_ONLY, which the tests hold every runbook to as well.
"""

import re
import shlex
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import yaml

from scripts.dev.prometheus import PrometheusError, ask

REPOSITORY = Path(__file__).resolve().parents[3]
RUNBOOKS = REPOSITORY / "docs" / "runbooks"
RULES = REPOSITORY / "infrastructure" / "monitoring" / "prometheus" / "rules.yml"
# What a Check command may be: a read-only make target, or kubectl only reading. Logs are bounded,
# never followed.
READ_ONLY = (
    re.compile(r"make (firing|dead-letters|backups|connection-budget)"),
    re.compile(r"make metric QUERY='[^']+'"),
    re.compile(r"kubectl --context windops (get|describe|top) [^;&|<>`$]+"),
    re.compile(
        r"kubectl --context windops logs (?!.*(--follow|\s-f\b))"
        r"[^;&|<>`$]*(--tail|--since)=\S+[^;&|<>`$]*"
    ),
)
_CHECK = re.compile(r"^\*\*Check\*\*\s*\n+```sh\n(.*?)```", re.MULTILINE | re.DOTALL)
failures: list[str] = []


@dataclass(frozen=True)
class Command:
    runbook: str
    text: str


def check_commands(directory: Path = RUNBOOKS) -> list[Command]:
    """Every command under a **Check** heading, in each runbook."""
    return [
        Command(path.name, line.strip())
        for path in sorted(directory.glob("*.md"))
        for block in _CHECK.findall(path.read_text())
        for line in block.splitlines()
        if line.strip()
    ]


def read_only(command: str) -> bool:
    return any(pattern.fullmatch(command) for pattern in READ_ONLY)


def runbook_urls() -> dict[str, str]:
    rules = yaml.safe_load(RULES.read_text())
    return {
        rule["alert"]: rule["annotations"]["runbook_url"]
        for group in rules["groups"]
        for rule in group["rules"]
        if "alert" in rule
    }


def check(condition: bool, message: str, detail: str = "") -> None:
    if condition:
        print(f"ok - {message}", flush=True)
        return
    failures.append(message)
    print(f"not ok - {message}\n  {detail.strip()[:600]}", flush=True)


def check_loaded_alerts() -> None:
    wanted = runbook_urls()
    try:
        groups = ask("rules")["groups"]
    except PrometheusError as error:
        check(False, "Prometheus lists its rules", str(error))
        return
    loaded = {
        rule["name"]: rule.get("annotations", {}).get("runbook_url", "")
        for group in groups
        for rule in group["rules"]
        if rule["type"] == "alerting"
    }
    wrong = {name: loaded.get(name) for name, url in wanted.items() if loaded.get(name) != url}
    check(not wrong, f"each of {len(wanted)} loaded alerts links its runbook", str(wrong))


def check_runbook_commands() -> None:
    for command in check_commands():
        label = f"{command.runbook}: {command.text}"
        if not read_only(command.text):
            check(False, label, "not a read-only command")
            continue
        result = subprocess.run(
            shlex.split(command.text), cwd=REPOSITORY, capture_output=True, text=True,
            timeout=180, check=False,
        )  # fmt: skip
        check(result.returncode == 0, label, result.stderr or result.stdout)


def main() -> int:
    check_loaded_alerts()
    check_runbook_commands()
    if failures:
        print(f"{len(failures)} failed", file=sys.stderr)
        return 1
    print("Every alert links its runbook, and every runbook's checks run")
    return 0


if __name__ == "__main__":
    sys.exit(main())
