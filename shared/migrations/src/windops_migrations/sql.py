"""SQL as the service's own login, from inside its pod (M15, step 5).

    kubectl exec -i deployment/windops-fault-detection -- \\
        python -m windops_migrations sql --tenant north-sea < statement.sql

The demo seed reads and writes a few rows no API offers, such as holding the detector off a turbine
while its history arrives. Locally it could sign in at the PostgreSQL pod, but Azure has no such
pod, and its server takes only Entra logins from inside the network. A service's pod is where its
own login works in both places: a password locally, Entra on Azure (connection.py).

The statement comes on standard input, so nothing in it appears in a process listing. Row-level
security is FORCEd on tenant tables, so it runs in one tenant, or across them all only when asked.
Each row is printed with its columns joined by `|`, as `psql --no-align --tuples-only` prints them.

Several statements, separated by `;`, run in one transaction, as `psql --command` runs them, and the
last one's rows are printed. A check's clean-up needs that: it lifts a table's never-change trigger,
deletes its own rows and puts the trigger back, all or nothing (ADR 0065). The statements are our
own constants, with no `;` inside a value.
"""

from collections.abc import Iterable, Sequence
from typing import Any

from sqlalchemy import Engine, text

from windops_migrations.tenancy import ALL_TENANTS_SETTING, TENANT_SETTING


def statements(text_: str) -> list[str]:
    return [part.strip() for part in text_.split(";") if part.strip()]


def run(engine: Engine, statement: str, tenant: str = "") -> list[tuple[Any, ...]]:
    """Run the statements in one transaction, in the tenant given or across them all, and return
    the rows of the last that returns any."""
    with engine.begin() as connection:
        if connection.dialect.name == "postgresql":
            # As in_tenant: each lasts only until this transaction ends.
            connection.execute(
                text("SELECT set_config(:tenant, :value, true), set_config(:everyone, :all, true)"),
                {"tenant": TENANT_SETTING, "value": tenant, "everyone": ALL_TENANTS_SETTING,
                 "all": "" if tenant else "on"},
            )  # fmt: skip
        rows: list[tuple[Any, ...]] = []
        for each in statements(statement):
            result = connection.execute(text(each))
            if result.returns_rows:
                rows = [tuple(row) for row in result]
        return rows


def rows_text(rows: Iterable[Sequence[Any]]) -> str:
    return "\n".join("|".join("" if value is None else str(value) for value in row) for row in rows)


def main(statement: str, tenant: str) -> str:
    from windops_migrations.connection import create_sync_service_engine

    if not statement.strip():
        raise ValueError("No SQL on standard input")
    engine = create_sync_service_engine(pool_size=1, max_overflow=0)
    try:
        return rows_text(run(engine, statement, tenant))
    finally:
        engine.dispose()
