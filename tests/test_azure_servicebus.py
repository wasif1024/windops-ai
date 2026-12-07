"""Each Service Bus subscription keeps exactly its own rule (ADR 0064)."""

import itertools
from pathlib import Path
from typing import Any

import pytest
from windops_events.servicebus import SUBSCRIPTIONS

from scripts.setup import azure_servicebus
from scripts.setup.azure_servicebus import RULE, keep_one_rule, problem, problems, rules_of

ROOT = Path(__file__).resolve().parent.parent
PLACE = azure_servicebus.where("sb-windops", "rg-windops-staging-data", "sub")


class FakeBus:
    """Service Bus's rules as ARM lists them, changed by az's create and delete."""

    def __init__(self, rules: dict[tuple[str, str], dict[str, str]]) -> None:
        self.rules = rules
        self.changes: list[tuple[str, str, str]] = []

    @staticmethod
    def target(arguments: tuple[str, ...]) -> tuple[str, str]:
        found = dict(itertools.pairwise(arguments))
        return found["--topic-name"], found["--subscription-name"]

    def az_json(self, *arguments: str) -> list[dict[str, Any]]:
        assert arguments[:5] == ("servicebus", "topic", "subscription", "rule", "list")
        rules = self.rules.get(self.target(arguments), {})
        return [{"name": n, "sqlFilter": {"sqlExpression": f}} for n, f in rules.items()]

    def az(self, *arguments: str) -> str:
        found = dict(itertools.pairwise(arguments))
        key, name = self.target(arguments), found["--name"]
        self.changes.append((arguments[4], f"{key[0]}/{key[1]}", name))
        if arguments[4] == "create":
            self.rules.setdefault(key, {})[name] = found["--filter-sql-expression"]
        else:
            # A subscription is never left with no rule while it is put right.
            assert len(self.rules[key]) > 1, f"{key} would have no rule"
            del self.rules[key][name]
        return ""


def as_deployed(rules: dict[str, str]) -> dict[tuple[str, str], dict[str, str]]:
    return {(s.topic, s.durable): dict(rules) for s in SUBSCRIPTIONS}


def test_a_subscription_with_no_rule_is_named_as_receiving_nothing() -> None:
    assert "receives nothing" in problem({}, "sys.Label = 'a'")
    assert problem({RULE: "sys.Label = 'a'"}, "sys.Label = 'a'") == ""
    assert "$Default" in problem({RULE: "sys.Label = 'a'", "$Default": "1=1"}, "sys.Label = 'a'")
    assert problem({RULE: "sys.Label = 'b'"}, "sys.Label = 'a'")


def test_a_rule_other_than_sql_has_no_filter_text() -> None:
    assert rules_of([{"name": "$Default", "sqlFilter": None}, {"name": RULE}]) == {
        "$Default": "",
        RULE: "",
    }


def test_every_subscription_ends_with_only_its_own_rule() -> None:
    """As found after one run: some with $Default only, some with none, some with both."""
    rules: dict[tuple[str, str], dict[str, str]] = {}
    for number, s in enumerate(SUBSCRIPTIONS):
        if number % 3 == 0:
            rules[(s.topic, s.durable)] = {"$Default": "1=1"}
        elif number % 3 == 1:
            rules[(s.topic, s.durable)] = {}
        else:
            rules[(s.topic, s.durable)] = {"$Default": "1=1", RULE: "sys.Label = 'wrong'"}
    bus = FakeBus(rules)
    assert keep_one_rule(bus.az, bus.az_json, PLACE) == []
    assert problems(bus.az_json, PLACE) == []
    # Created before anything is removed.
    for name in {where for _, where, _ in bus.changes}:
        mine = [change for change, at, _ in bus.changes if at == name]
        assert mine == sorted(mine), name  # "create" sorts before "delete"


def test_subscriptions_already_right_are_left_alone() -> None:
    bus = FakeBus({})
    for topic, name, expected in azure_servicebus.wanted():
        bus.rules[(topic, name)] = {RULE: expected}
    assert keep_one_rule(bus.az, bus.az_json, PLACE) == []
    assert bus.changes == []


def test_a_rule_that_does_not_stay_fails_the_deploy() -> None:
    bus = FakeBus(as_deployed({}))

    def az_losing_rules(*arguments: str) -> str:
        return ""  # Succeeds, as the Bicep's writes did, and leaves nothing.

    wrong = keep_one_rule(az_losing_rules, bus.az_json, PLACE)
    assert len(wrong) == len(SUBSCRIPTIONS)
    assert all("receives nothing" in line for line in wrong)


def test_the_bicep_writes_the_rule_by_this_name_and_never_default() -> None:
    bicep = (ROOT / "infrastructure/azure/bicep/modules/data.bicep").read_text()
    rules = bicep[bicep.index("resource subscriptionRules") :]
    rules = rules[: rules.index("\n]\n")]
    assert f"name: '{RULE}'" in rules
    assert "name: '$Default'" not in rules


def test_the_deploy_puts_the_rules_right_and_prove_checks_them(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from scripts.setup import azure_deploy

    bus = FakeBus(as_deployed({"$Default": "1=1"}))
    monkeypatch.setattr(azure_deploy, "az", bus.az)
    monkeypatch.setattr(azure_deploy, "az_json", bus.az_json)
    config = {"environment": "staging", "subscription": "sub"}
    outputs = {"serviceBusNamespace": "sb-windops.servicebus.windows.net"}
    assert azure_deploy.servicebus_place(config, outputs) == PLACE
    azure_deploy.keep_one_rule_each(config, outputs)
    assert problems(bus.az_json, PLACE) == []
    source = Path(azure_deploy.__file__).read_text()
    up = source[source.index("def up(") : source.index("def down(")]
    prove = source[source.index("def prove(") : source.index("def platform(")]
    assert "keep_one_rule_each(config, outputs)" in up
    assert "problems(az_json, servicebus_place(config, outputs))" in prove


def test_a_deploy_that_cannot_put_them_right_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    from scripts.setup import azure_deploy

    bus = FakeBus(as_deployed({}))
    monkeypatch.setattr(azure_deploy, "az", lambda *arguments: "")
    monkeypatch.setattr(azure_deploy, "az_json", bus.az_json)
    config = {"environment": "staging", "subscription": "sub"}
    outputs = {"serviceBusNamespace": "sb-windops.servicebus.windows.net"}
    with pytest.raises(azure_deploy.AzureError, match="without their rule"):
        azure_deploy.keep_one_rule_each(config, outputs)
