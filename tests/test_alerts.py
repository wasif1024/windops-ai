"""Every SRS 10.3 alert, each routed by severity and owner (M13.7, ADR 0052)."""

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
RULES = yaml.safe_load((ROOT / "infrastructure/monitoring/prometheus/rules.yml").read_text())
ALERTS = {r["alert"]: r for g in RULES["groups"] for r in g["rules"] if "alert" in r}
_MANAGER = next(
    d
    for d in yaml.safe_load_all(
        (ROOT / "infrastructure/monitoring/alertmanager/alertmanager.yaml").read_text()
    )
    if d and d["kind"] == "ConfigMap"
)
CONFIG = yaml.safe_load(_MANAGER["data"]["alertmanager.yml"])
SEVERITIES = ("critical", "warning", "info")
OWNERS = ("platform", "fleet", "agents", "security", "evaluation")

# SRS 10.3's alert categories, each with the alerts that cover it.
CATEGORIES = {
    "service unavailability": ("WindopsTargetDown", "WindopsDataStoreDown"),
    "sustained errors and latency": ("WindopsServiceErrors", "WindopsServiceSlow"),
    "repeated tool failures": ("WindopsAgentToolFailing",),
    "excessive model cost": ("WindopsModelCostHigh", "WindopsAgentBudgetExhausted"),
    "breakers left open": ("WindopsCircuitBreakerOpen",),
    "failed ingestion": ("WindopsTelemetryRejected", "WindopsRequestsShed"),
    "stale data": (
        "WindopsTelemetryStale",
        "WindopsTelemetrySilent",
        "WindopsTelemetryDelayed",
        "WindopsWeatherStale",
    ),
    "event backlog": ("WindopsOutboxBacklog", "WindopsConsumerLag", "WindopsDeadLetterMessages"),
    "suspicious authorization failures": ("WindopsManyAccessDenials", "WindopsManyFailedSignIns"),
    "security-relevant administrator events": (
        "WindopsBreakGlassStarted",
        "WindopsAdministratorRoleGranted",
    ),
}


def matches(route: dict[str, Any], labels: dict[str, str]) -> bool:
    for matcher in route.get("matchers", []):
        key, value = re.fullmatch(r'(\w+)="([^"]*)"', matcher).groups()  # type: ignore[union-attr]
        if labels.get(key) != value:
            return False
    return True


def receiver_for(labels: dict[str, str], route: dict[str, Any] = CONFIG["route"]) -> str:
    """Where Alertmanager sends an alert: the deepest route that matches, as it decides."""
    for child in route.get("routes", []):
        if matches(child, labels):
            return receiver_for(labels, child)
    return str(route["receiver"])


@pytest.mark.parametrize("category", sorted(CATEGORIES))
def test_every_srs_category_has_an_alert(category: str) -> None:
    for alert in CATEGORIES[category]:
        assert alert in ALERTS, alert


@pytest.mark.parametrize("name", sorted(ALERTS))
def test_every_alert_has_a_severity_an_owner_and_a_summary(name: str) -> None:
    rule = ALERTS[name]
    assert rule["labels"]["severity"] in SEVERITIES
    assert rule["labels"]["owner"] in OWNERS
    assert rule["annotations"]["summary"]


@pytest.mark.parametrize("name", sorted(ALERTS))
def test_every_alert_reaches_its_owner_at_its_severity(name: str) -> None:
    labels = ALERTS[name]["labels"]
    suffix = {"critical": "-page", "warning": "", "info": "-record"}[labels["severity"]]
    assert receiver_for(labels) == f"{labels['owner']}{suffix}"


@pytest.mark.parametrize("owner", OWNERS)
@pytest.mark.parametrize("severity", SEVERITIES)
def test_each_owner_has_a_receiver_for_each_severity(owner: str, severity: str) -> None:
    names = {r["name"] for r in CONFIG["receivers"]}
    assert receiver_for({"owner": owner, "severity": severity}) in names


def test_an_alert_with_no_owner_still_reaches_someone() -> None:
    assert receiver_for({"severity": "warning"}) == "platform"


def test_a_critical_alert_holds_back_its_owners_warnings_in_one_namespace() -> None:
    (rule,) = CONFIG["inhibit_rules"]
    assert rule["source_matchers"] == ['severity="critical"']
    assert rule["target_matchers"] == ['severity="warning"']
    assert set(rule["equal"]) == {"owner", "namespace"}


def test_a_page_comes_at_once_and_again_each_hour() -> None:
    for owner in OWNERS:
        route = next(r for r in CONFIG["route"]["routes"] if matches(r, {"owner": owner}))
        page = next(r for r in route["routes"] if matches(r, {"severity": "critical"}))
        assert (page["group_wait"], page["repeat_interval"]) == ("10s", "1h")
