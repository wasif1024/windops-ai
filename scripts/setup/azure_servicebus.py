"""Each Service Bus subscription keeps exactly one rule, its own subjects (ADR 0064).

A subscription with no rule receives nothing: Service Bus drops each message no subscription
accepts. The Bicep once replaced the `$Default` rule Service Bus makes with each subscription, and
after one run 9 of the 15 had no rule at all, though every rule write had succeeded. Events from
telemetry, cases and audit were lost without an error anywhere.

So the Bicep writes a rule of its own, `subjects`, and after each deploy this:
1. creates `subjects` with the filter `windops_events.servicebus` sets, wherever it is missing or
   differs, before removing anything, so a subscription is never left with no rule;
2. removes every other rule, `$Default` among them, so it receives only its own subjects;
3. reads each subscription's rules again, and fails the deploy unless each has exactly its own.

Prove reads them once more, as a deploy since may have changed them.
"""

from collections.abc import Callable
from typing import Any

from windops_events.servicebus import SUBSCRIPTIONS, filter_for

RULE = "subjects"

Az = Callable[..., Any]


def wanted() -> list[tuple[str, str, str]]:
    """(topic, subscription, filter) for every consumer."""
    return [(s.topic, s.durable, filter_for(s.subject)) for s in SUBSCRIPTIONS]


def rules_of(rules: list[dict[str, Any]]) -> dict[str, str]:
    """A subscription's rules, by name, as their SQL filters: '' for any other kind."""
    return {
        rule["name"]: ((rule.get("sqlFilter") or {}).get("sqlExpression") or "") for rule in rules
    }


def problem(rules: dict[str, str], expected: str) -> str:
    """What is wrong with one subscription's rules, or '' if nothing is."""
    if not rules:
        return "has no rule, so it receives nothing"
    if rules != {RULE: expected}:
        return f"has {rules}, not only {RULE}: {expected}"
    return ""


def where(namespace: str, group: str, subscription: str) -> list[str]:
    return ["--subscription", subscription, "--resource-group", group,
            "--namespace-name", namespace]  # fmt: skip


def listed(az_json: Az, place: list[str], topic: str, name: str) -> dict[str, str]:
    return rules_of(az_json("servicebus", "topic", "subscription", "rule", "list", *place,
                            "--topic-name", topic, "--subscription-name", name))  # fmt: skip


def problems(az_json: Az, place: list[str]) -> list[str]:
    found = []
    for topic, name, expected in wanted():
        wrong = problem(listed(az_json, place, topic, name), expected)
        if wrong:
            found.append(f"{topic}/{name} {wrong}")
    return found


def keep_one_rule(az: Az, az_json: Az, place: list[str]) -> list[str]:
    """Make each subscription's rules exactly its own, then read them again. Returns what was
    wrong after that, which should be nothing."""
    for topic, name, expected in wanted():
        rules = listed(az_json, place, topic, name)
        target = [*place, "--topic-name", topic, "--subscription-name", name]
        if rules.get(RULE) != expected:
            print(f"Service Bus {topic}/{name}: setting its rule to {expected}")
            az("servicebus", "topic", "subscription", "rule", "create", *target, "--name", RULE,
               "--filter-type", "SqlFilter", "--filter-sql-expression", expected,
               "--output", "none")  # fmt: skip
        for other in sorted(set(rules) - {RULE}):
            print(f"Service Bus {topic}/{name}: removing its rule {other}")
            az("servicebus", "topic", "subscription", "rule", "delete", *target, "--name", other,
               "--output", "none")  # fmt: skip
    return problems(az_json, place)
