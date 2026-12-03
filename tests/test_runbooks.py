"""The runbooks cover every alert, truly, and their checks only read (M14.4)."""

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts.checks.foundation.runbooks import READ_ONLY, check_commands, read_only, runbook_urls
from scripts.dev.prometheus import alert_lines, series_lines
from scripts.setup.workloads import Workload, batches, merged, running

ROOT = Path(__file__).resolve().parent.parent
RUNBOOKS = ROOT / "docs" / "runbooks"
RULES = yaml.safe_load((ROOT / "infrastructure/monitoring/prometheus/rules.yml").read_text())
ALERTS = {r["alert"]: r for g in RULES["groups"] for r in g["rules"] if "alert" in r}
BASE = "https://github.com/wasif1024/windops-ai/blob/main/docs/runbooks/"
PAGES = sorted(RUNBOOKS.glob("*.md"))
TARGETS = set(re.findall(r"^([a-z][a-z0-9-]*):", (ROOT / "Makefile").read_text(), re.MULTILINE))


def sections(path: Path) -> dict[str, str]:
    """Each `## Heading`'s text, by heading."""
    parts = re.split(r"^## (.+)$", path.read_text(), flags=re.MULTILINE)
    return dict(zip(parts[1::2], parts[2::2], strict=True))


def anchor(heading: str) -> str:
    """GitHub's anchor for a heading."""
    return re.sub(r"[^a-z0-9 -]", "", heading.lower()).replace(" ", "-")


@pytest.mark.parametrize("name", sorted(ALERTS))
def test_every_alert_links_its_owners_runbook(name: str) -> None:
    rule = ALERTS[name]
    url = rule["annotations"]["runbook_url"]
    assert url == f"{BASE}{rule['labels']['owner']}.md#{name.lower()}"
    assert runbook_urls()[name] == url


@pytest.mark.parametrize("name", sorted(ALERTS))
def test_every_alert_has_a_whole_runbook_at_its_severity(name: str) -> None:
    labels = ALERTS[name]["labels"]
    text = sections(RUNBOOKS / f"{labels['owner']}.md")[name]
    assert text.lstrip().startswith(f"**{labels['severity'].capitalize()}.**"), name
    for part in ("**Check**", "**Fix**", "**Confirm:**"):
        assert part in text, (name, part)


def test_every_alert_runbook_is_for_a_real_alert() -> None:
    for owner in ("platform", "fleet", "security", "agents", "evaluation"):
        assert set(sections(RUNBOOKS / f"{owner}.md")) <= set(ALERTS), owner


def test_the_index_lists_every_alert_once() -> None:
    index = (RUNBOOKS / "README.md").read_text()
    for name, rule in ALERTS.items():
        labels = rule["labels"]
        owner, severity = labels["owner"], labels["severity"]
        row = f"| [{name}]({owner}.md#{name.lower()}) | {owner} | {severity} |"
        assert index.count(row) == 1, name


@pytest.mark.parametrize("page", PAGES, ids=lambda p: p.name)
def test_every_make_target_named_exists(page: Path) -> None:
    named = set(re.findall(r"`make ([a-z][a-z0-9-]*)", page.read_text()))
    named |= set(re.findall(r"^make ([a-z][a-z0-9-]*)", page.read_text(), re.MULTILINE))
    assert named - TARGETS == set()


@pytest.mark.parametrize("page", PAGES, ids=lambda p: p.name)
def test_every_link_resolves(page: Path) -> None:
    for target in re.findall(r"\]\(([^)\s]+)\)", page.read_text()):
        if target.startswith("http"):
            continue
        path, _, fragment = target.partition("#")
        linked = (page.parent / path).resolve() if path else page
        assert linked.exists(), target
        if fragment and linked.suffix == ".md":
            assert fragment in {anchor(h) for h in sections(linked)} | {
                anchor(h) for h in re.findall(r"^#{2,4} (.+)$", linked.read_text(), re.MULTILINE)
            }, target


def test_every_alert_runbook_has_check_commands_that_only_read() -> None:
    commands = check_commands()
    assert len({c.runbook for c in commands}) == 5
    for command in commands:
        assert read_only(command.text), command


@pytest.mark.parametrize(
    "command",
    [
        "make metric QUERY='up == 0'",
        "make firing",
        "kubectl --context windops get pods --namespace windops-data",
        "kubectl --context windops logs deploy/windops-weather --namespace windops-mcp --tail=5",
    ],
)
def test_reading_commands_are_allowed(command: str) -> None:
    assert read_only(command)


@pytest.mark.parametrize(
    "command",
    [
        "make restore BACKUP=20261202T020000Z",
        "make postgres-provision",
        "kubectl --context windops delete pod windops-postgres-0",
        "kubectl --context windops scale deploy/windops-asset --replicas=0",
        "kubectl --context windops get pods; kubectl delete ns windops-data",
        "kubectl --context windops get pods && make restore",
        "kubectl --context windops logs deploy/windops-asset --follow --tail=5",
        "kubectl --context windops logs deploy/windops-asset -f --tail=5",
        "kubectl --context windops logs deploy/windops-asset",
        "kubectl --context windops exec windops-postgres-0 -- psql --command='DROP TABLE x'",
        "kubectl get pods",
        "make metric QUERY='up' ; make restore",
    ],
)
def test_changing_commands_are_refused(command: str) -> None:
    assert not read_only(command)
    assert READ_ONLY


def test_firing_alerts_show_their_runbooks_firing_first() -> None:
    alerts: list[dict[str, Any]] = [
        {
            "state": "pending",
            "labels": {"alertname": "A", "severity": "warning"},
            "annotations": {},
        },
        {
            "state": "firing",
            "labels": {"alertname": "B", "severity": "critical", "owner": "fleet"},
            "annotations": {"summary": "down", "runbook_url": "https://example/b"},
        },
    ]
    lines = alert_lines(alerts)
    assert lines[0].startswith("firing   B") and "owner=fleet" in lines[0]
    assert lines[2].strip() == "https://example/b"
    assert lines[3].startswith("pending  A") and "owner=platform" in lines[3]
    assert lines[5].strip() == "no runbook"


def test_a_series_shows_its_value_and_labels_without_noise() -> None:
    data = {
        "resultType": "vector",
        "result": [{"metric": {"__name__": "up", "job": "x", "workload": "w"}, "value": [1, "0"]}],
    }
    assert series_lines(data) == ["           0  workload=w"]


def listing(*items: tuple[str, str, int]) -> dict[str, Any]:
    return {
        "items": [
            {"metadata": {"namespace": ns, "name": name}, "spec": {"replicas": replicas}}
            for ns, name, replicas in items
        ]
    }


def test_pausing_leaves_the_data_stores_the_system_and_the_collector() -> None:
    found = running(
        listing(
            ("windops-application", "windops-asset", 1),
            ("windops-observability", "windops-otel-collector", 1),
            ("windops-observability", "windops-grafana", 1),
            ("windops-data", "windops-redis", 1),
            ("windops-system", "windops-gateway", 1),
            ("windops-mcp", "windops-mcp-postgres", 0),
        ),
        "deployment",
    )
    assert [w.name for w in found] == ["windops-asset", "windops-grafana"]


def test_pausing_again_keeps_the_first_counts() -> None:
    saved = [Workload("windops-application", "deployment", "windops-asset", 2)]
    found = [Workload("windops-application", "deployment", "windops-alarm", 1)]
    assert {(w.name, w.replicas) for w in merged(saved, found)} == {
        ("windops-asset", 2),
        ("windops-alarm", 1),
    }


def test_resuming_brings_services_first_four_at_a_time() -> None:
    workloads = [Workload("windops-observability", "deployment", "windops-grafana", 1)] + [
        Workload("windops-application", "deployment", f"windops-s{i}", 1) for i in range(5)
    ]
    groups = batches(workloads)
    assert [len(g) for g in groups] == [4, 2]
    assert groups[-1][-1].name == "windops-grafana"
