#!/usr/bin/env python3
"""Each PostgreSQL login's share of the server's connections (ADR 0056).

    uv run python -m scripts.setup.connection_budget

Every service's pool may open `WINDOPS_DATABASE_POOL_SIZE` connections plus
`WINDOPS_DATABASE_MAX_OVERFLOW` more, from `.env.example`, or from its own Deployment where that
sets them. Its share is that, for each replica the local overlay runs, plus one for its migration
Job, which can run beside it. Keycloak's share is its pool's maximum.

`make postgres-provision` limits each login to its share, so a service that runs away is refused
itself, and cannot take the connections every other service needs. The shares, the administrator's
own allowance and the slots PostgreSQL keeps for superusers must fit within `max_connections`: this
prints the budget, and fails when they do not.
"""

import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import yaml
from windops_migrations import pool_limits

from scripts.setup.provision_postgres import (
    DIAGNOSTICS,
    SERVICE_NAMESPACES,
    database_name,
)

REPOSITORY = Path(__file__).resolve().parents[2]
LOCAL_OVERLAY = REPOSITORY / "infrastructure" / "kubernetes" / "overlays" / "local"
KEYCLOAK = REPOSITORY / "infrastructure" / "security" / "keycloak"
POSTGRES = REPOSITORY / "infrastructure" / "data" / "postgres" / "postgres.yaml"
SETTINGS = REPOSITORY / ".env.example"
# PostgreSQL's default superuser_reserved_connections, which no login but a superuser may use.
SUPERUSER_RESERVED = 3
# The administrator's own: backups and restores, provisioning, migrations' checks and make checks.
ADMINISTRATOR = 6
# A service's migration Job signs in as the service, and can run while the service does.
MIGRATION = 1


class BudgetError(RuntimeError):
    pass


def render(directory: Path) -> list[dict[str, Any]]:
    out = subprocess.run(
        ["kubectl", "kustomize", str(directory)], capture_output=True, text=True, check=True
    ).stdout
    return [document for document in yaml.safe_load_all(out) if document]


def max_connections(manifest: Path = POSTGRES) -> int:
    found = re.search(r"max_connections=(\d+)", manifest.read_text())
    if not found:
        raise BudgetError(f"{manifest.name} does not set max_connections")
    return int(found.group(1))


def settings(path: Path = SETTINGS) -> dict[str, str]:
    values = {}
    for line in path.read_text().splitlines():
        name, separator, value = line.partition("=")
        if separator and not line.startswith("#"):
            values[name.strip()] = value.strip()
    return values


def environment(deployment: dict[str, Any]) -> dict[str, str]:
    """The literal env values of a Deployment's first container."""
    container = deployment["spec"]["template"]["spec"]["containers"][0]
    return {e["name"]: e["value"] for e in container.get("env", []) if "value" in e}


def has_migration(service: str) -> bool:
    return (REPOSITORY / "services" / f"{service}-service" / "deploy" / "migrate-job.yaml").exists()


def shares() -> dict[str, int]:
    """Each login, by the most connections its workloads may open at once."""
    deployments = {
        d["metadata"]["name"]: d for d in render(LOCAL_OVERLAY) if d["kind"] == "Deployment"
    }
    defaults = settings()
    found = {}
    for service in [*SERVICE_NAMESPACES, DIAGNOSTICS]:
        deployment = deployments.get(f"windops-{service}")
        if deployment is None:
            raise BudgetError(f"The local overlay has no Deployment for {service}")
        size, overflow = pool_limits({**defaults, **environment(deployment)})
        replicas = deployment["spec"].get("replicas", 1)
        found[database_name(service)] = replicas * (size + overflow) + (
            MIGRATION if has_migration(service) else 0
        )
    keycloak = next(d for d in render(KEYCLOAK) if d["kind"] == "Deployment")
    pool = int(environment(keycloak).get("KC_DB_POOL_MAX_SIZE", 100))
    found[database_name("keycloak")] = keycloak["spec"].get("replicas", 1) * pool
    return found


def budget() -> tuple[dict[str, int], int, int]:
    """The shares, what they need with the administrator's and the reserved, and what is allowed."""
    found = shares()
    return found, sum(found.values()) + ADMINISTRATOR + SUPERUSER_RESERVED, max_connections()


def main() -> int:
    try:
        found, needed, allowed = budget()
    except BudgetError as error:
        print(error, file=sys.stderr)
        return 1
    for login, share in sorted(found.items(), key=lambda item: (-item[1], item[0])):
        print(f"  {login:36} {share:3}")
    print(f"  {'the administrator':36} {ADMINISTRATOR:3}")
    print(f"  {'reserved for superusers':36} {SUPERUSER_RESERVED:3}")
    print(f"{needed} of PostgreSQL's {allowed} connections")
    if needed > allowed:
        print(
            f"Over by {needed - allowed}: shrink a pool, or raise max_connections", file=sys.stderr
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
