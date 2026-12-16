#!/usr/bin/env python3
"""The Python dependency audit: pip-audit on the locked dependencies, with a narrow exception list.

The same rules as the frontend's audit (frontend/scripts/audit.mjs). An advisory may be excepted
only while no fixed version exists. Each exception in audit-exceptions.json names one advisory, its
package and the last vulnerable version, a review date and the reason. The audit fails on:

- any advisory that is not excepted;
- an exception whose package has published a version past its last vulnerable one, as the fix now
  exists and must be taken;
- an exception past its review date;
- an exception that no longer matches anything, so stale entries are removed.

    make audit
"""

import datetime
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import httpx
from packaging.version import Version

ROOT = Path(__file__).resolve().parents[2]
EXCEPTIONS = ROOT / "audit-exceptions.json"
REQUIREMENTS = ROOT / ".venv/audit-requirements.txt"


def advisories(requirements: Path) -> dict[str, dict[str, str]]:
    """Every advisory pip-audit reports, by ID, with its package and version."""
    done = subprocess.run(
        [
            sys.executable,
            "-m",
            "pip_audit",
            "--strict",
            "--disable-pip",
            "--format=json",
            "--requirement",
            str(requirements),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if not done.stdout.strip():
        raise SystemExit(f"pip-audit gave no report:\n{done.stderr}")
    found = {}
    for dependency in json.loads(done.stdout)["dependencies"]:
        for vulnerability in dependency.get("vulns", []):
            found[vulnerability["id"]] = {
                "package": dependency["name"],
                "version": dependency["version"],
                "fix": ", ".join(vulnerability.get("fix_versions", [])),
            }
    return found


def latest(package: str) -> str:
    """The package's newest release on PyPI."""
    answer = httpx.get(f"https://pypi.org/pypi/{package}/json", timeout=20)
    answer.raise_for_status()
    return str(answer.json()["info"]["version"])


def failures(
    found: dict[str, dict[str, str]],
    exceptions: dict[str, dict[str, Any]],
    today: datetime.date,
    newest: Any = latest,
) -> list[str]:
    failed = []
    for id_, advisory in found.items():
        if id_ in exceptions:
            print(f"Excepted until {exceptions[id_]['review_by']}: {id_}, {advisory['package']}")
        else:
            fix = f", fixed in {advisory['fix']}" if advisory["fix"] else ""
            failed.append(f"{advisory['package']} {advisory['version']}: {id_}{fix}")
    for id_, exception in exceptions.items():
        if id_ not in found:
            failed.append(
                f"{id_} is excepted, but no longer reported: remove it from {EXCEPTIONS.name}"
            )
            continue
        if not exception.get("reason"):
            failed.append(f"{id_}'s exception gives no reason")
        if today > datetime.date.fromisoformat(exception["review_by"]):
            failed.append(f"{id_}'s exception was to be reviewed by {exception['review_by']}")
        published = newest(exception["package"])
        if Version(published) > Version(exception["vulnerable_through"]):
            failed.append(
                f"{exception['package']} {published} is published, after the last vulnerable "
                f"{exception['vulnerable_through']}: take it, and remove {id_} from "
                f"{EXCEPTIONS.name}"
            )
    return failed


def main() -> None:
    exceptions = json.loads(EXCEPTIONS.read_text())
    found = advisories(REQUIREMENTS)
    failed = failures(found, exceptions, datetime.datetime.now(datetime.UTC).date())
    if failed:
        print("The dependency audit failed:\n- " + "\n- ".join(failed), file=sys.stderr)
        raise SystemExit(1)
    print(f"The dependency audit passed: {len(found)} advisories, all excepted for now")


if __name__ == "__main__":
    main()
