"""The demo seed and the smoke test (SRS 11.4, M14.5)."""

import re
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from windops_simulator.fleet import DEMO_TURBINES
from windops_simulator.scenarios import SCENARIOS

from scripts.checks.smoke import NAMESPACES, turbines, unready
from scripts.setup import demo_seed
from scripts.setup.demo_seed import (
    DEMO_FAULTS,
    REPLAY,
    REPOSITORY_SEEDS,
    deliveries,
    investigations_allowed,
)

ROOT = Path(__file__).resolve().parent.parent
MAKEFILE = (ROOT / "Makefile").read_text()


def test_a_demo_seed_never_pays_for_claude() -> None:
    assert investigations_allowed("rehearse")
    assert not investigations_allowed("off")
    assert not investigations_allowed("claude")
    assert not investigations_allowed("")


def test_every_demo_tenant_has_a_recorded_fault_on_a_turbine_of_its_own() -> None:
    tenants = {t.tenant_id for t in DEMO_TURBINES}
    assert {f.tenant for f in DEMO_FAULTS} == tenants
    live = {t.turbine_id for t in DEMO_TURBINES}
    for fault in DEMO_FAULTS:
        assert fault.turbine not in live, "the simulator streams that turbine live"
        assert fault.farm in {t.wind_farm_id for t in DEMO_TURBINES if t.tenant_id == fault.tenant}
        assert fault.scenario in SCENARIOS


@pytest.mark.parametrize("fault", DEMO_FAULTS, ids=lambda f: f.turbine)
def test_the_replay_is_the_scenarios_last_two_hours_on_the_demo_turbine(fault: object) -> None:
    end = datetime(2026, 12, 3, 12, tzinfo=UTC)
    sent = deliveries(fault, end)  # type: ignore[arg-type]
    # Some are broken text on purpose: the scenario's link trouble.
    items = [i for i in sent if isinstance(i, dict)]
    assert items and len(items) > len(sent) / 2
    demo: Any = fault
    assert {i["turbine_id"] for i in items if "turbine_id" in i} == {demo.turbine}
    assert {i["tenant_id"] for i in items if "tenant_id" in i} == {demo.tenant}
    times = [
        datetime.fromisoformat(i["event_time"])
        for i in items
        if isinstance(i.get("event_time"), str)
    ]
    assert max(times) <= end
    # A device sends what it kept through link trouble, up to an hour late.
    assert min(times) >= end - REPLAY - timedelta(hours=1)
    # The fault is under way well before the replay begins, so the whole replay shows it.
    scenario = SCENARIOS[demo.scenario]
    assert scenario.faults[0].onset_after < scenario.duration - REPLAY - timedelta(hours=1)


def test_the_seed_runs_the_existing_seeds_by_their_targets() -> None:
    for target in REPOSITORY_SEEDS:
        assert re.search(rf"^{target}:", MAKEFILE, re.MULTILINE), target


def test_unready_workloads_are_named() -> None:
    listing = {
        "items": [
            {"metadata": {"namespace": "windops-data", "name": "windops-postgres"},
             "spec": {"replicas": 1}, "status": {"readyReplicas": 1}},
            {"metadata": {"namespace": "windops-application", "name": "windops-asset"},
             "spec": {"replicas": 1}, "status": {}},
            {"metadata": {"namespace": "windops-mcp", "name": "windops-mcp-tavily"},
             "spec": {"replicas": 0}, "status": {}},
            {"metadata": {"namespace": "kube-system", "name": "coredns"},
             "spec": {"replicas": 1}, "status": {}},
        ]
    }  # fmt: skip
    assert unready(listing) == ["windops-application/windops-asset"]
    assert "kube-system" not in NAMESPACES


def test_a_fleets_turbines_are_read_from_every_farm() -> None:
    fleet = {
        "wind_farms": [{"turbines": [{"turbine_id": "a"}]}, {"turbines": [{"turbine_id": "b"}]}]
    }
    assert [t["turbine_id"] for t in turbines(fleet)] == ["a", "b"]
    assert turbines({}) == []


def test_the_seeds_sql_runs_in_the_services_own_pod_with_the_statement_on_stdin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Azure has no PostgreSQL pod, and its server takes only Entra logins (ADR 0063)."""
    calls: list[tuple[list[str], str]] = []

    def run(command: list[str], **options: Any) -> subprocess.CompletedProcess[str]:
        calls.append((command, options["input"]))
        return subprocess.CompletedProcess(command, 0, "c-1|pending_review\n", "")

    monkeypatch.setattr(subprocess, "run", run)
    fault = DEMO_FAULTS[0]
    assert demo_seed.case_of(fault) == ("c-1", "pending_review")
    command, statement = calls[0]
    assert "deployment/windops-investigation" in command
    assert command[-5:] == ["-m", "windops_migrations", "sql", "--tenant", fault.tenant]
    assert "SELECT case_id, status FROM cases" in statement
    assert "row_security" not in statement
    demo_seed.hold_detector(fault, hold=True)
    command, statement = calls[1]
    assert "deployment/windops-fault-detection" in command
    assert statement.startswith("INSERT INTO turbine_watch") and ";" not in statement


def test_the_seeds_sql_says_why_it_failed(monkeypatch: pytest.MonkeyPatch) -> None:
    def run(command: list[str], **options: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(command, 1, "", "permission denied for table cases")

    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(RuntimeError, match="permission denied"):
        demo_seed.case_of(DEMO_FAULTS[0])


def test_on_azure_the_seed_takes_its_secrets_from_its_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Azure keeps them only in Key Vault, and the deploy passes them in (ADR 0063)."""
    from scripts.checks.fleet import asset
    from scripts.setup import identity_seed

    def no_cluster(*_: Any, **__: Any) -> Any:
        raise AssertionError("read from the cluster or a file")

    monkeypatch.setattr(asset, "kubectl", no_cluster)
    monkeypatch.setattr(identity_seed, "read_passwords", no_cluster)
    monkeypatch.setenv("WINDOPS_INTERNAL_SIGNING_KEY", "signing")
    monkeypatch.setenv("WINDOPS_KEYCLOAK_ADMIN_PASSWORD", "admin")
    assert asset.signing_key() == "signing"
    assert identity_seed.admin_password() == "admin"


def test_locally_the_seed_reads_the_password_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from scripts.setup import identity_seed

    secrets_file = tmp_path / "secrets.local.keycloak.env"
    secrets_file.write_text("password=from-the-file\n")
    monkeypatch.delenv("WINDOPS_KEYCLOAK_ADMIN_PASSWORD", raising=False)
    monkeypatch.setattr(identity_seed, "ADMIN_SECRET_FILE", secrets_file)
    assert identity_seed.admin_password() == "from-the-file"
