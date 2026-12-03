"""Every PostgreSQL login's share of connections fits what the server allows (ADR 0056)."""

import re
from pathlib import Path

import pytest
import yaml
from windops_migrations import pool_limits
from windops_migrations.connection import DEFAULT_MAX_OVERFLOW, DEFAULT_POOL_SIZE

from scripts.setup import connection_budget
from scripts.setup.provision_postgres import (
    PLATFORM_DATABASES,
    SERVICE_NAMESPACES,
    database_name,
    provisioning_sql,
)

ROOT = Path(__file__).resolve().parent.parent
POSTGRES = ROOT / "infrastructure" / "data" / "postgres" / "postgres.yaml"


@pytest.fixture(scope="module")
def budget() -> tuple[dict[str, int], int, int]:
    return connection_budget.budget()


def test_the_shares_fit_what_postgresql_allows(budget: tuple[dict[str, int], int, int]) -> None:
    _, needed, allowed = budget
    assert needed <= allowed, f"{needed} needed of {allowed}: run make connection-budget"


def test_every_login_has_a_share(budget: tuple[dict[str, int], int, int]) -> None:
    shares, _, _ = budget
    logins = {database_name(s) for s in [*SERVICE_NAMESPACES, *PLATFORM_DATABASES]}
    assert set(shares) == logins
    assert all(share > 0 for share in shares.values())


def test_provisioning_limits_every_login_to_its_share(
    budget: tuple[dict[str, int], int, int],
) -> None:
    shares, _, _ = budget
    passwords = dict.fromkeys([*SERVICE_NAMESPACES, *PLATFORM_DATABASES], "local-only")
    sql = provisioning_sql(passwords, shares)
    for login, share in shares.items():
        assert f"ALTER ROLE {login} CONNECTION LIMIT {share};" in sql


def test_the_defaults_are_the_settings() -> None:
    settings = connection_budget.settings()
    assert pool_limits(settings) == (DEFAULT_POOL_SIZE, DEFAULT_MAX_OVERFLOW)
    assert pool_limits({}) == (DEFAULT_POOL_SIZE, DEFAULT_MAX_OVERFLOW)
    assert pool_limits(
        {"WINDOPS_DATABASE_POOL_SIZE": "10", "WINDOPS_DATABASE_MAX_OVERFLOW": "0"}
    ) == (
        10,
        0,
    )


@pytest.mark.parametrize(
    "main",
    sorted([*ROOT.glob("services/*/src/*/main.py"), *ROOT.glob("mcp-servers/*/src/*/*.py")]),
    ids=lambda path: f"{path.parts[-4]}/{path.name}",
)
def test_no_service_sizes_its_pool_in_code(main: Path) -> None:
    """A size in code would escape the budget: it belongs in the Deployment's env."""
    text = main.read_text()
    assert not re.search(r"create_service_engine\([^)]*(pool_size|max_overflow)", text), main


def test_keycloak_caps_its_pool() -> None:
    keycloak = next(
        d for d in connection_budget.render(connection_budget.KEYCLOAK) if d["kind"] == "Deployment"
    )
    assert int(connection_budget.environment(keycloak)["KC_DB_POOL_MAX_SIZE"]) <= 20


def test_the_agent_runtimes_pool_covers_its_worker_slots() -> None:
    deployment = next(
        d
        for d in yaml.safe_load_all(
            (ROOT / "services" / "agent-runtime-service" / "deploy" / "deployment.yaml").read_text()
        )
        if d and d["kind"] == "Deployment"
    )
    env = connection_budget.environment(deployment)
    slots = int(env.get("WINDOPS_RUNTIME_WORKER_SLOTS", 2))
    size, _ = pool_limits({**connection_budget.settings(), **env})
    assert size >= slots + 3


def test_postgresql_has_memory_for_every_connection() -> None:
    text = POSTGRES.read_text()
    shared_buffers = int(re.search(r"shared_buffers=(\d+)MB", text).group(1))  # type: ignore[union-attr]
    limit = re.search(r"limits:\s*\n(?:.*\n)*?\s*memory: (\d+)(Mi|Gi)", text)
    assert limit
    mebibytes = int(limit.group(1)) * (1024 if limit.group(2) == "Gi" else 1)
    # About 2 MiB for each connection, beside the shared buffers, with half as much again to spare.
    needed = shared_buffers + 2 * connection_budget.max_connections()
    assert mebibytes >= needed * 1.5


def test_make_shows_the_budget() -> None:
    assert "scripts.setup.connection_budget" in (ROOT / "Makefile").read_text()
