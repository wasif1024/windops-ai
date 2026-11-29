"""Autoscalers for every stateless workload, in the production-style example only (K8S-003).

ADR 0049.
"""

import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts.generate.autoscaling import (
    LIMIT_SHARE,
    MINIMUM,
    NEVER,
    OUTPUT,
    cpu_limit,
    deployments,
    generate,
    millicores,
)

ROOT = Path(__file__).resolve().parent.parent
OVERLAYS = ROOT / "infrastructure" / "kubernetes" / "overlays"


def rendered(overlay: str) -> list[dict[str, Any]]:
    out = subprocess.run(
        ["kubectl", "kustomize", str(OVERLAYS / overlay)],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return [d for d in yaml.safe_load_all(out) if d]


def test_the_autoscalers_are_up_to_date() -> None:
    """When this fails, run: make autoscaling"""
    for path, text in generate().items():
        assert (OUTPUT / path).read_text() == text, path


def test_every_workload_scales_or_says_why_it_never_does() -> None:
    documents = rendered("production-example")
    scaled = {
        (d["metadata"]["namespace"], d["spec"]["scaleTargetRef"]["name"])
        for d in documents
        if d["kind"] == "HorizontalPodAutoscaler"
    }
    for deployment in deployments():
        key = (deployment["metadata"]["namespace"], deployment["metadata"]["name"])
        assert (key in scaled) != (key[1] in NEVER), key
    assert all(reason for reason in NEVER.values())


def test_each_scales_on_cpu_below_its_limit_and_keeps_two_replicas() -> None:
    limits = {d["metadata"]["name"]: cpu_limit(d) for d in deployments()}
    for hpa in (
        d for d in rendered("production-example") if d["kind"] == "HorizontalPodAutoscaler"
    ):
        spec = hpa["spec"]
        (metric,) = spec["metrics"]
        target = metric["resource"]["target"]
        assert (metric["resource"]["name"], target["type"]) == ("cpu", "AverageValue")
        limit = limits[spec["scaleTargetRef"]["name"]]
        assert millicores(target["averageValue"]) == int(limit * LIMIT_SHARE) < limit
        assert MINIMUM == spec["minReplicas"] < spec["maxReplicas"]


def test_the_autoscalers_own_the_replica_count_in_the_example() -> None:
    for deployment in (d for d in rendered("production-example") if d["kind"] == "Deployment"):
        name = deployment["metadata"]["name"]
        if name not in NEVER:
            assert "replicas" not in deployment["spec"], name


@pytest.mark.parametrize("overlay", ["local", "ci"])
def test_local_and_ci_run_one_replica_each_with_no_autoscaling(overlay: str) -> None:
    """K8S-007: a check turns autoscaling on when it needs it."""
    documents = rendered(overlay)
    assert not [d for d in documents if d["kind"] == "HorizontalPodAutoscaler"]
    assert {d["spec"]["replicas"] for d in documents if d["kind"] == "Deployment"} == {1}
