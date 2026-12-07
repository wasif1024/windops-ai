"""SQL as a service's own login, wherever the platform runs (ADR 0065).

The checks read and tidy a few rows no API offers. Locally they sign in at the PostgreSQL pod with
`psql`, as the service's login. Azure has no such pod, and its server takes only Entra logins from
inside the network, so there the same statements run in the service's own pod, through
`python -m windops_migrations sql`, signed in as the service is. The Azure pipeline sets
WINDOPS_SQL_IN_SERVICE_PODS; nothing else changes.

Either way the statements see every tenant, as the checks' `psql` always did with
`windops.all_tenants`, unless a statement sets its own tenant, and the output is psql's: one row
a line, columns joined by `|`.
"""

import os
import subprocess

from scripts.lib.settings import KUBE_CONTEXT

IN_SERVICE_PODS = "WINDOPS_SQL_IN_SERVICE_PODS"
APPLICATION, DATA = "windops-application", "windops-data"


def in_service_pods() -> bool:
    return bool(os.environ.get(IN_SERVICE_PODS))


def deployment_of(database: str) -> str:
    """windops_fault_detection is the database of deployment/windops-fault-detection."""
    return "windops-" + database.removeprefix("windops_").replace("_", "-")


def as_service(
    database: str, statement: str, *, all_tenants: bool = False
) -> subprocess.CompletedProcess[str]:
    """Run the statements as the service that owns `database`. `all_tenants` adds the setting the
    local `psql` needs; in the service's pod every tenant is seen anyway."""
    if in_service_pods():
        return subprocess.run(
            ["kubectl", "--context", KUBE_CONTEXT, "exec", "--stdin",
             f"deployment/{deployment_of(database)}", f"--namespace={APPLICATION}", "--",
             "python", "-m", "windops_migrations", "sql", "--all-tenants"],
            input=statement, capture_output=True, text=True, check=False,
        )  # fmt: skip
    everyone = "SELECT set_config('windops.all_tenants', 'on', false); " if all_tenants else ""
    return subprocess.run(
        ["kubectl", "--context", KUBE_CONTEXT, f"--namespace={DATA}", "exec", "windops-postgres-0",
         "--", "psql", "--no-psqlrc", "--quiet", "--tuples-only", "--no-align",
         f"--username={database}", f"--dbname={database}", "--set=ON_ERROR_STOP=1",
         f"--command={everyone}{statement}"],
        capture_output=True, text=True, check=False,
    )  # fmt: skip
