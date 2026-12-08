#!/usr/bin/env python3
"""A release rolls out with no downtime, and a broken one is rolled back by itself (M15.8).

The pipeline's Release stage runs this after the services' migrations (ADR 0067):

- **a rolling release:** every Deployment of ours rolls to a new revision, a few at a time. Each
  keeps its old pod until the new one is ready (`maxUnavailable: 0`), and an old pod is taken out of
  its Service before it stops (a `preStop` pause). The new revisions run the same signed images: in
  one run there is one build, and the next commit's run rolls its own images the same way.
- **a broken release:** Web BFF, which every API call goes through, is released with a setting it
  refuses at start. Its new pod never becomes ready, so the release is rolled back to the previous
  revision, while the old pod goes on answering.

Throughout, a watcher asks the public address, through the WAF, every second for the console, the
sign-in page's configuration, and a signed-in operator's identity and fleet. Not one request may
fail. Any release that does not become ready is rolled back the same way, and fails the check.

    make azure-release
"""

import json
import os
import subprocess
import sys
import threading
import time
from collections import Counter
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

import httpx

from scripts.checks.agents.progress import API, TENANT, Operator
from scripts.checks.identity.identity import Realm
from scripts.lib.settings import KUBE_CONTEXT
from scripts.setup.identity_seed import PUBLIC_URL, keycloak_public

NAMESPACES = ("windops-system", "windops-application", "windops-mcp")
PART_OF = "app.kubernetes.io/part-of=windops"
RELEASE = "windops.io/release"
CAUSE = "kubernetes.io/change-cause"
REVISION = "deployment.kubernetes.io/revision"
# Deployments rolled side by side: each adds one pod while it rolls, so the nodes have room.
AT_ONCE = 4
READY_WITHIN = "600s"
# The broken release: Web BFF, with a log level it refuses, so it exits at start.
BROKEN, BROKEN_NAMESPACE = "windops-web-bff", "windops-system"
BAD_SETTING = "WINDOPS_LOG_LEVEL=VERBOSE"
BROKEN_WITHIN = "180s"
# How often the watcher asks, and how long it goes on once a release is done.
EVERY_SECONDS, SETTLE_SECONDS = 1.0, 15


class ReleaseError(RuntimeError):
    pass


class RolledBackError(ReleaseError):
    """The release did not become ready, and the previous revision runs again."""


def kubectl(*arguments: str) -> str:
    # The checks trust only the WAF's certificate through SSL_CERT_FILE; signing in to the cluster
    # needs Azure's public roots.
    environment = {k: v for k, v in os.environ.items() if k != "SSL_CERT_FILE"}
    result = subprocess.run(
        ["kubectl", "--context", KUBE_CONTEXT, *arguments],
        capture_output=True, text=True, check=False, env=environment,
    )  # fmt: skip
    if result.returncode != 0:
        raise ReleaseError(f"kubectl {' '.join(arguments[:2])}: {result.stderr.strip()[-600:]}")
    return result.stdout


def deployments() -> list[tuple[str, str]]:
    """Each Deployment of ours, as (name, namespace)."""
    found = []
    for namespace in NAMESPACES:
        listed = json.loads(kubectl("get", "deployments", f"--namespace={namespace}",
                                    f"--selector={PART_OF}", "--output=json"))  # fmt: skip
        found += [(item["metadata"]["name"], namespace) for item in listed["items"]]
    return sorted(found)


def revision(name: str, namespace: str) -> str:
    found = json.loads(kubectl("get", "deployment", name, f"--namespace={namespace}",
                               "--output=json"))  # fmt: skip
    return str(found["metadata"].get("annotations", {}).get(REVISION, "?"))


def release(
    name: str, namespace: str, change: Sequence[str], cause: str, within: str = READY_WITHIN
) -> str:
    """Make the change, and wait until the new revision is ready. If it is not, roll back to the
    revision before it, wait for that, and raise RolledBackError. Returns the new revision."""
    before = revision(name, namespace)
    # The cause first, so the new ReplicaSet records it in the rollout history.
    kubectl("annotate", "deployment", name, f"--namespace={namespace}", f"{CAUSE}={cause}",
            "--overwrite")  # fmt: skip
    kubectl(*change)
    try:
        kubectl("rollout", "status", f"deployment/{name}", f"--namespace={namespace}",
                f"--timeout={within}")  # fmt: skip
    except ReleaseError as error:
        kubectl("rollout", "undo", f"deployment/{name}", f"--namespace={namespace}")
        # After the undo, which brings back the old revision's own cause: the history then names
        # the rollback, and the broken release keeps its name.
        kubectl("annotate", "deployment", name, f"--namespace={namespace}",
                f"{CAUSE}=rolled back from {cause}", "--overwrite")  # fmt: skip
        kubectl("rollout", "status", f"deployment/{name}", f"--namespace={namespace}",
                f"--timeout={READY_WITHIN}")  # fmt: skip
        raise RolledBackError(f"{name} was not ready within {within}, so it was rolled back from "
                         f"the revision after {before}: {error}") from error  # fmt: skip
    return revision(name, namespace)


def roll_forward(name: str, namespace: str, label: str) -> str:
    patch = {"spec": {"template": {"metadata": {"annotations": {RELEASE: label}}}}}
    return release(name, namespace, [
        "patch", "deployment", name, f"--namespace={namespace}", "--type=merge",
        f"--patch={json.dumps(patch)}",
    ], f"release {label}")  # fmt: skip


def roll_broken(label: str) -> None:
    release(BROKEN, BROKEN_NAMESPACE, [
        "set", "env", f"deployment/{BROKEN}", f"--namespace={BROKEN_NAMESPACE}", BAD_SETTING,
    ], f"release {label}-broken: {BAD_SETTING}, which it refuses", BROKEN_WITHIN)  # fmt: skip


# ----------------------------------------------------------------------------------- the watcher


@dataclass(eq=False)  # A thread: compared and hashed by identity.
class Watcher(threading.Thread):
    """Asks the public address, through the WAF, every second, and keeps each failure."""

    operator: Operator
    asked: Counter[str] = field(default_factory=Counter)
    failed: list[str] = field(default_factory=list)
    stop: threading.Event = field(default_factory=threading.Event)

    def __post_init__(self) -> None:
        super().__init__(daemon=True)

    def targets(self) -> list[tuple[str, Callable[[], httpx.Response]]]:
        console = PUBLIC_URL.removesuffix("/auth") + "/"
        sign_in = f"{PUBLIC_URL}/realms/windops/.well-known/openid-configuration"
        return [
            ("the console", lambda: httpx.get(console, timeout=10)),
            ("the sign-in page's configuration", lambda: httpx.get(sign_in, timeout=10)),
            ("the operator's identity", lambda: httpx.get(
                f"{API}/me", headers=self.operator.headers(), timeout=10)),
            ("the operator's fleet", lambda: httpx.get(
                f"{API}/fleet", headers=self.operator.headers(), timeout=10)),
        ]  # fmt: skip

    def run(self) -> None:
        targets = self.targets()
        while not self.stop.is_set():
            for what, ask in targets:
                self.asked[what] += 1
                try:
                    answer = ask()
                    if answer.status_code != 200:
                        self.failed.append(f"{time.strftime('%H:%M:%S')} {what}: "
                                           f"{answer.status_code} {answer.text[:120]}")  # fmt: skip
                except (httpx.HTTPError, RuntimeError) as error:
                    self.failed.append(f"{time.strftime('%H:%M:%S')} {what}: "
                                       f"{type(error).__name__} {str(error)[:120]}")  # fmt: skip
            self.stop.wait(EVERY_SECONDS)

    def finish(self) -> tuple[int, list[str]]:
        time.sleep(SETTLE_SECONDS)
        self.stop.set()
        self.join(timeout=60)
        return sum(self.asked.values()), list(self.failed)


def watching(operator: Operator, work: Callable[[], None]) -> tuple[int, list[str]]:
    watcher = Watcher(operator)
    watcher.start()
    try:
        work()
    finally:
        asked, failed = watcher.finish()
    return asked, failed


def check(condition: bool, message: str, detail: str = "") -> None:
    if not condition:
        raise ReleaseError(f"not ok - {message}\n{detail.strip()[:3000]}")
    print(f"ok - {message}", flush=True)


def summary(asked: int, failed: list[str]) -> str:
    return f"{len(failed)} of {asked} requests through the WAF failed"


# ----------------------------------------------------------------------------------------- steps


def rolling_release(operator: Operator, label: str) -> None:
    chosen = deployments()
    rolled: list[str] = []
    problems: list[str] = []

    def roll_all() -> None:
        with ThreadPoolExecutor(max_workers=AT_ONCE) as pool:
            futures = {pool.submit(roll_forward, name, namespace, label): name
                       for name, namespace in chosen}  # fmt: skip
            for future, name in futures.items():
                try:
                    future.result()
                    rolled.append(name)
                except ReleaseError as error:
                    problems.append(str(error))

    started = time.monotonic()
    asked, failed = watching(operator, roll_all)
    minutes = (time.monotonic() - started) / 60
    check(not problems, f"All {len(chosen)} Deployments rolled to release {label}, each ready "
          f"before its old pod stopped, in {minutes:.0f} minutes", "\n".join(problems))  # fmt: skip
    check(asked > 0 and not failed, f"No downtime while they rolled: {summary(asked, failed)}",
          "\n".join(failed[:40]))  # fmt: skip


def broken_release(operator: Operator, label: str) -> None:
    before = revision(BROKEN, BROKEN_NAMESPACE)
    outcome: list[BaseException] = []

    def roll() -> None:
        try:
            roll_broken(label)
        except ReleaseError as error:
            outcome.append(error)

    asked, failed = watching(operator, roll)
    check(bool(outcome) and isinstance(outcome[0], RolledBackError),
          f"A broken release of {BROKEN}, {BAD_SETTING}, never becomes ready, and is rolled back",
          str(outcome[0]) if outcome else "The broken release became ready")  # fmt: skip
    template = json.loads(kubectl("get", "deployment", BROKEN, f"--namespace={BROKEN_NAMESPACE}",
                                  "--output=json"))  # fmt: skip
    settings = [f"{e['name']}={e.get('value', '')}"
                for c in template["spec"]["template"]["spec"]["containers"]
                for e in c.get("env", [])]  # fmt: skip
    status = template["status"]
    check(BAD_SETTING not in settings
          and status.get("readyReplicas", 0) == status.get("replicas", -1)
          == template["spec"]["replicas"] and status.get("updatedReplicas") == status["replicas"],
          f"{BROKEN} runs revision {before}'s pod spec again, all its replicas ready "
          f"(now revision {revision(BROKEN, BROKEN_NAMESPACE)})",
          json.dumps(status))  # fmt: skip
    check(
        asked > 0 and not failed,
        f"Its old pod answered throughout: {summary(asked, failed)}",
        "\n".join(failed[:40]),
    )


def main(argv: Sequence[str] | None = None) -> int:
    label = (list(argv) if argv is not None else sys.argv[1:] or [time.strftime("%Y%m%d%H%M")])[0]
    try:
        with keycloak_public():
            operator = Operator(Realm(PUBLIC_URL), TENANT)
            print(f"Rolling every Deployment to release {label}, watching through the WAF",
                  flush=True)  # fmt: skip
            rolling_release(operator, label)
            print(f"Releasing a broken {BROKEN}, which must be rolled back", flush=True)
            broken_release(operator, label)
    except (ReleaseError, RuntimeError, httpx.HTTPError) as error:
        print(error, file=sys.stderr)
        return 1
    print("Releases roll with no downtime, and a broken one is rolled back by itself")
    return 0


if __name__ == "__main__":
    sys.exit(main())
