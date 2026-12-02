#!/usr/bin/env python3
"""Back up, restore and verify PostgreSQL and Qdrant (DAT-003, ADR 0055).

    uv run python -m scripts.setup.backup backup
    uv run python -m scripts.setup.backup list
    uv run python -m scripts.setup.backup restore 20261202T020000Z [windops_asset ...]
    uv run python -m scripts.setup.backup verify 20261202T020000Z

The CronJob windops-backup backs up nightly onto the windops-backups volume. Each command here runs
the same image as a Job, from the CronJob's own template, so it has the same access and no more:

- **backup** runs one now, then copies it off the node into backups/, which git ignores. The volume
  is on the same machine as the data, so only the copy survives losing it.
- **restore** pauses the services that use what it restores, restores it, and starts them again.
  Each database is replaced in one transaction. A backup only on this machine is copied back first.
- **verify** restores everything beside the originals and compares, touching nothing live.
"""

import contextlib
import hashlib
import json
import re
import subprocess
import sys
import time
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

from scripts.lib.settings import KUBE_CONTEXT

CONTEXT = KUBE_CONTEXT
REPOSITORY = Path(__file__).resolve().parents[2]
LOCAL_BACKUPS = REPOSITORY / "backups"
NAMESPACE = "windops-data"
CRONJOB = "windops-backup"
VOLUME = "windops-backups"
# The namespaces of the services that read the databases and collections.
SERVICE_NAMESPACES = ("windops-system", "windops-application", "windops-mcp")
# Qdrant's collections are the Knowledge Service's alone.
COLLECTION_OWNER = "windops-knowledge"
BACKUP_NAME = re.compile(r"^\d{8}T\d{6}Z$")
DONE = re.compile(r"Backed up to (\d{8}T\d{6}Z):")


class BackupError(RuntimeError):
    pass


def kubectl(*arguments: str, stdin: str | None = None, check: bool = True) -> str:
    result = subprocess.run(
        ["kubectl", "--context", CONTEXT, *arguments],
        input=stdin, capture_output=True, text=True, check=False,
    )  # fmt: skip
    if check and result.returncode != 0:
        raise BackupError(f"kubectl {' '.join(arguments[:3])} failed: {result.stderr.strip()}")
    return result.stdout


def job_manifest(name: str, command: Sequence[str], deadline: int = 3600) -> dict[str, Any]:
    """A Job from the CronJob's template, running this command instead."""
    cronjob = json.loads(
        kubectl("get", "cronjob", CRONJOB, f"--namespace={NAMESPACE}", "--output=json")
    )
    template: dict[str, Any] = cronjob["spec"]["jobTemplate"]
    spec = template["spec"]
    spec["activeDeadlineSeconds"] = deadline
    spec["template"]["spec"]["containers"][0]["command"] = list(command)
    return {
        "apiVersion": "batch/v1",
        "kind": "Job",
        "metadata": {
            "name": name,
            "namespace": NAMESPACE,
            "labels": template["metadata"]["labels"],
        },
        "spec": spec,
    }


def run_job(prefix: str, command: Sequence[str], deadline: int = 3600) -> tuple[bool, str]:
    """Run the command as a Job to its end. Return whether it succeeded, and its log."""
    name = f"{prefix}-{time.strftime('%Y%m%d%H%M%S', time.gmtime())}"
    kubectl("apply", "--filename=-", stdin=json.dumps(job_manifest(name, command, deadline)))
    try:
        while True:
            status = json.loads(
                kubectl("get", "job", name, f"--namespace={NAMESPACE}", "--output=json")
            )
            conditions = {
                c["type"] for c in status["status"].get("conditions", []) if c["status"] == "True"
            }
            if conditions & {"Complete", "Failed"}:
                log = kubectl("logs", f"job/{name}", f"--namespace={NAMESPACE}", check=False)
                return "Complete" in conditions, log
            time.sleep(5)
    finally:
        kubectl("delete", "job", name, f"--namespace={NAMESPACE}", "--wait=false", check=False)


# ------------------------------------------------------------------------------- the volume


@contextlib.contextmanager
def volume_pod(*, writable: bool = False) -> Iterator[str]:
    """A pod with the backup volume mounted, to copy backups on and off it."""
    name = f"windops-backup-copy-{time.strftime('%H%M%S', time.gmtime())}"
    manifest = job_manifest(name, ["sleep", "3600"])["spec"]["template"]
    manifest["spec"]["restartPolicy"] = "Never"
    for mount in manifest["spec"]["containers"][0]["volumeMounts"]:
        if mount["name"] == "backups":
            mount["readOnly"] = not writable
    pod = {"apiVersion": "v1", "kind": "Pod", "metadata": {**manifest["metadata"], "name": name,
           "namespace": NAMESPACE}, "spec": manifest["spec"]}  # fmt: skip
    kubectl("apply", "--filename=-", stdin=json.dumps(pod))
    try:
        kubectl(
            "wait",
            "--for=condition=Ready",
            f"pod/{name}",
            f"--namespace={NAMESPACE}",
            "--timeout=120s",
        )
        yield name
    finally:
        kubectl(
            "delete", "pod", name, f"--namespace={NAMESPACE}", "--now", "--wait=false", check=False
        )


def in_cluster() -> list[str]:
    with volume_pod() as pod:
        listing = kubectl("exec", pod, f"--namespace={NAMESPACE}", "--", "ls", "-1", "/backups")
    return sorted(n for n in listing.split() if BACKUP_NAME.match(n))


def on_this_machine() -> list[str]:
    if not LOCAL_BACKUPS.exists():
        return []
    return sorted(p.name for p in LOCAL_BACKUPS.iterdir() if BACKUP_NAME.match(p.name))


def checksums_match(directory: Path) -> bool:
    """Every file against SHA256SUMS, as the restore checks it on the cluster."""
    for line in (directory / "SHA256SUMS").read_text().splitlines():
        digest, path = line.split(maxsplit=1)
        if hashlib.sha256((directory / path).read_bytes()).hexdigest() != digest:
            return False
    return True


def pull(name: str) -> Path:
    """Copy a backup off the node, and check it arrived whole."""
    LOCAL_BACKUPS.mkdir(exist_ok=True)
    with volume_pod() as pod:
        reader = subprocess.Popen(
            ["kubectl", "--context", CONTEXT, "exec", pod, f"--namespace={NAMESPACE}", "--",
             "tar", "-cf", "-", "-C", "/backups", name],
            stdout=subprocess.PIPE,
        )  # fmt: skip
        subprocess.run(
            ["tar", "-xf", "-", "-C", str(LOCAL_BACKUPS)], stdin=reader.stdout, check=True
        )
        if reader.wait() != 0:
            raise BackupError(f"Could not copy {name} off the node")
    directory = LOCAL_BACKUPS / name
    if not checksums_match(directory):
        raise BackupError(f"The copy of {name} does not match its checksums")
    return directory


def push(name: str) -> None:
    """Copy a backup from this machine back onto the volume, as after losing the cluster."""
    directory = LOCAL_BACKUPS / name
    if not checksums_match(directory):
        raise BackupError(f"{directory} does not match its checksums")
    with volume_pod(writable=True) as pod:
        writer = subprocess.Popen(
            ["kubectl", "--context", CONTEXT, "exec", "--stdin", pod, f"--namespace={NAMESPACE}",
             "--", "tar", "-xf", "-", "-C", "/backups"],
            stdin=subprocess.PIPE,
        )  # fmt: skip
        subprocess.run(
            ["tar", "-cf", "-", "-C", str(LOCAL_BACKUPS), name], stdout=writer.stdin, check=True
        )
        if writer.stdin:
            writer.stdin.close()
        if writer.wait() != 0:
            raise BackupError(f"Could not copy {name} onto the volume")


# ------------------------------------------------------------------------------ the commands


def backup() -> str:
    """Back up now, copy it off the node, and return its name."""
    started = time.monotonic()
    succeeded, log = run_job("windops-backup-now", ["windops-backup"])
    print(log.rstrip())
    found = DONE.search(log)
    if not succeeded or not found:
        raise BackupError("The backup failed. Its log is above")
    name = found.group(1)
    directory = pull(name)
    print(
        f"Copied to {directory.relative_to(REPOSITORY)}, "
        f"in {time.monotonic() - started:.0f} s in all"
    )
    return name


def users_of(items: Sequence[str]) -> list[str]:
    """The Deployments to pause: each service whose database or collection is restored."""
    names = {item.replace("_", "-") for item in items if item.startswith("windops_")}
    if any(not item.startswith("windops_") for item in items):
        names.add(COLLECTION_OWNER)
    return sorted(names)


def deployments(names: Sequence[str]) -> dict[tuple[str, str], int]:
    """(namespace, name) to replicas, for each of these that exists."""
    found = {}
    for namespace in SERVICE_NAMESPACES:
        listing = json.loads(
            kubectl("get", "deployments", f"--namespace={namespace}", "--output=json")
        )
        for item in listing["items"]:
            if item["metadata"]["name"] in names:
                found[(namespace, item["metadata"]["name"])] = item["spec"].get("replicas", 1)
    return found


@contextlib.contextmanager
def paused(names: Sequence[str]) -> Iterator[None]:
    """Stop these services while their data is replaced, then start them as they were."""
    replicas = deployments(names)
    for namespace, name in replicas:
        kubectl("scale", f"deployment/{name}", f"--namespace={namespace}", "--replicas=0")
    for namespace, name in replicas:
        kubectl("wait", "--for=delete", "pod", f"--namespace={namespace}",
                f"--selector=app.kubernetes.io/name={name}", "--timeout=180s",
                check=False)  # fmt: skip
    print(f"Paused {len(replicas)} services")
    try:
        yield
    finally:
        for (namespace, name), count in replicas.items():
            kubectl(
                "scale", f"deployment/{name}", f"--namespace={namespace}", f"--replicas={count}"
            )
        for namespace, name in replicas:
            kubectl("rollout", "status", f"deployment/{name}", f"--namespace={namespace}",
                    "--timeout=600s", check=False)  # fmt: skip
        print(f"Started {len(replicas)} services again")


def contents(name: str) -> list[str]:
    """The databases and collections in a backup on the volume."""
    with volume_pod() as pod:
        listing = kubectl(
            "exec", pod, f"--namespace={NAMESPACE}", "--", "cat", f"/backups/{name}/SHA256SUMS"
        )
    files = [line.split(maxsplit=1)[1].removeprefix("./") for line in listing.splitlines()]
    return sorted(
        Path(f).stem
        for f in files
        if f.startswith(("postgres/", "qdrant/")) and not f.endswith(".sql")
    )


def restore(name: str, only: Sequence[str] = ()) -> float:
    """Restore a backup, or only some of it. Return how long the services were paused."""
    if name not in in_cluster():
        if name not in on_this_machine():
            raise BackupError(f"No backup named {name}, on the cluster or in backups/")
        print(f"Copying {name} back onto the cluster")
        push(name)
    items = list(only) or contents(name)
    started = time.monotonic()
    with paused(users_of(items)):
        succeeded, log = run_job("windops-restore", ["windops-restore", name, *only])
        print(log.rstrip())
        if not succeeded:
            raise BackupError("The restore failed, and changed nothing it reported failing on")
    return time.monotonic() - started


def verify(name: str) -> dict[str, bool]:
    """Restore each item beside the original and compare. Return each item's result."""
    succeeded, log = run_job("windops-verify", ["windops-verify", name], deadline=3 * 3600)
    results = {}
    for line in log.splitlines():
        outcome, _, item = line.partition(" ")
        if outcome in ("match", "differ"):
            results[item] = outcome == "match"
    if not results:
        raise BackupError(f"The verification did not run:\n{log}")
    if not succeeded and all(results.values()):
        raise BackupError(f"The verification failed:\n{log}")
    return results


def main(arguments: Sequence[str] = sys.argv[1:]) -> int:
    command, *rest = list(arguments) or ["help"]
    try:
        if command == "backup":
            backup()
        elif command == "list":
            local, cluster = set(on_this_machine()), set(in_cluster())
            for name in sorted(cluster | local):
                places = [
                    p for p, there in (("cluster", cluster), ("backups/", local)) if name in there
                ]
                print(f"{name}  {', '.join(places)}")
        elif command == "restore" and rest:
            elapsed = restore(rest[0], rest[1:])
            print(f"Restored {rest[0]}; services were paused for {elapsed:.0f} s")
        elif command == "verify" and rest:
            results = verify(rest[0])
            for item, matched in results.items():
                print(f"{'ok' if matched else 'not ok'} - {item}")
            return 0 if all(results.values()) else 1
        else:
            print(__doc__, file=sys.stderr)
            return 2
    except BackupError as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
