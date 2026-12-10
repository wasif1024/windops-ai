"""A rolling release with no downtime, and a broken one rolled back by itself (ADR 0067)."""

import json
import subprocess
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml

from scripts.checks import release
from scripts.setup import azure_platform

ROOT = Path(__file__).resolve().parent.parent
PIPELINE = (ROOT / "infrastructure/azure/pipelines/azure-pipelines.yml").read_text()


class FakeCluster:
    """kubectl against one Deployment: each change adds a revision, and a revision whose pod spec
    carries the bad setting never becomes ready."""

    def __init__(self) -> None:
        self.revisions: list[dict[str, Any]] = [{"env": [], "annotations": {}}]
        self.current = 0
        self.calls: list[tuple[str, ...]] = []
        self.refused = release.BAD_SETTING  # what the service refuses at start

    def template(self) -> dict[str, Any]:
        return self.revisions[self.current]

    def add(self, template: dict[str, Any]) -> None:
        self.revisions.append(template)
        self.current = len(self.revisions) - 1

    def __call__(self, *arguments: str) -> str:
        self.calls.append(arguments)
        verb = arguments[0]
        if verb == "get" and arguments[1] == "deployments":
            items = [{"metadata": {"name": "windops-web-bff"}}] if "windops-system" in \
                arguments[2] else []  # fmt: skip
            return json.dumps({"items": items})
        if verb == "get":
            env = self.template()["env"]
            return json.dumps({
                "metadata": {"annotations": {release.REVISION: str(self.current + 1)}},
                "spec": {"replicas": 1, "template": {"spec": {"containers": [{"env": env}]}}},
                "status": {"replicas": 1, "readyReplicas": 1, "updatedReplicas": 1},
            })  # fmt: skip
        if verb == "patch":
            patch = json.loads(arguments[-1].removeprefix("--patch="))
            annotations = patch["spec"]["template"]["metadata"]["annotations"]
            self.add({"env": list(self.template()["env"]), "annotations": annotations})
        if verb == "set":
            name, value = arguments[-1].split("=", 1)
            self.add({"env": [{"name": name, "value": value}], "annotations": {}})
        if verb == "rollout" and arguments[1] == "undo":
            self.add(dict(self.revisions[self.current - 1]))
        if verb == "rollout" and arguments[1] == "status":
            names = [f"{e['name']}={e['value']}" for e in self.template()["env"]]
            if self.refused in names:
                raise release.ReleaseError("deadline exceeded")
        return ""


@pytest.fixture
def cluster(monkeypatch: pytest.MonkeyPatch) -> FakeCluster:
    fake = FakeCluster()
    monkeypatch.setattr(release, "kubectl", fake)
    return fake


def test_a_release_records_its_cause_before_it_rolls(cluster: FakeCluster) -> None:
    assert release.roll_forward("windops-web-bff", "windops-system", "abc-1") == "2"
    verbs = [call[0] for call in cluster.calls]
    assert verbs.index("annotate") < verbs.index("patch") < verbs.index("rollout")
    assert cluster.template()["annotations"] == {release.RELEASE: "abc-1"}
    assert not any("undo" in call for call in cluster.calls)


def test_a_broken_release_is_rolled_back_to_the_revision_before_it(cluster: FakeCluster) -> None:
    release.roll_forward("windops-web-bff", "windops-system", "abc-1")
    with pytest.raises(release.RolledBackError, match="rolled back"):
        release.roll_broken("abc-1")
    assert ("rollout", "undo", "deployment/windops-web-bff", "--namespace=windops-system") in \
        cluster.calls  # fmt: skip
    assert cluster.template()["env"] == [] and cluster.template()["annotations"]


def test_the_broken_release_check_passes_only_when_it_was_rolled_back(
    cluster: FakeCluster, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(release, "watching", lambda operator, work: (work(), (40, []))[1])
    release.broken_release(object(), "abc-1")  # type: ignore[arg-type]
    monkeypatch.setattr(release, "BAD_SETTING", "WINDOPS_LOG_LEVEL=DEBUG")  # one it accepts
    with pytest.raises(release.ReleaseError, match="never becomes ready"):
        release.broken_release(object(), "abc-2")  # type: ignore[arg-type]


def test_a_failed_request_while_rolling_fails_the_release(
    cluster: FakeCluster, monkeypatch: pytest.MonkeyPatch
) -> None:
    failed = ["10:00:01 the operator's fleet: 502 Bad Gateway"]
    monkeypatch.setattr(release, "watching", lambda operator, work: (work(), (40, failed))[1])
    with pytest.raises(release.ReleaseError, match="1 of 40 requests"):
        release.rolling_release(object(), "abc-1")  # type: ignore[arg-type]


def test_the_cluster_is_asked_without_the_wafs_certificate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, Any] = {}

    def run(command: list[str], **options: Any) -> Any:
        seen.update(options["env"])
        return type("Done", (), {"returncode": 0, "stdout": "{}", "stderr": ""})()

    monkeypatch.setenv("SSL_CERT_FILE", "waf.pem")
    monkeypatch.setattr(subprocess, "run", run)
    release.kubectl("get", "deployments")
    assert "SSL_CERT_FILE" not in seen


def test_every_deployment_drains_before_it_stops() -> None:
    documents = [d for d in azure_platform.rendered(azure_platform.OVERLAY)
                 if azure_platform.chosen(d)]  # fmt: skip
    deployments = [azure_platform.drain_before_stop(d) for d in documents
                   if d["kind"] == "Deployment"]  # fmt: skip
    assert len(deployments) > 25
    for deployment in deployments:
        spec = deployment["spec"]
        assert spec["strategy"].get("type", "RollingUpdate") in ("RollingUpdate", "Recreate")
        if spec["strategy"].get("type") == "RollingUpdate":
            assert spec["strategy"]["rollingUpdate"]["maxUnavailable"] == 0
        for container in spec["template"]["spec"]["containers"]:
            assert container["lifecycle"]["preStop"] == {
                "sleep": {"seconds": azure_platform.DRAIN_SECONDS}
            }
        grace = spec["template"]["spec"].get("terminationGracePeriodSeconds", 30)
        assert grace > azure_platform.DRAIN_SECONDS


def test_the_release_stage_migrates_then_rolls_then_smoke_tests() -> None:
    stage = PIPELINE[PIPELINE.index("- stage: Release") : PIPELINE.index("- stage: RemoveCompute")]
    assert "dependsOn: Flow" in stage
    steps = [stage.index(f"azure_deploy {name}") for name in ("migrate", "release", "smoke")]
    assert steps == sorted(steps)
    assert "scripts/checks/release.py" in PIPELINE
    # Each job within a hosted job's hour.
    assert stage.count("timeoutInMinutes: 60") == 2 and "dependsOn: migrate" in stage


def test_the_watcher_runs_as_a_thread_and_keeps_each_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A real watcher, its requests answered here: the first fleet call fails, the rest pass."""
    answers: list[str] = []

    def get(url: str, **options: Any) -> httpx.Response:
        answers.append(url)
        if url.endswith("/fleet") and answers.count(url) == 1:
            return httpx.Response(502, text="Bad Gateway")
        return httpx.Response(200, text="ok")

    class Signed:
        def headers(self) -> dict[str, str]:
            return {"Authorization": "Bearer token"}

    monkeypatch.setattr(httpx, "get", get)
    monkeypatch.setattr(release, "EVERY_SECONDS", 0.01)
    monkeypatch.setattr(release, "SETTLE_SECONDS", 0.05)
    asked, failed = release.watching(Signed(), lambda: time.sleep(0.1))  # type: ignore[arg-type]
    assert asked >= 8 and len(answers) == asked
    assert len(failed) == 1 and "the operator's fleet: 502" in failed[0]


def test_the_gateway_looks_up_pod_addresses_again_well_within_the_drain() -> None:
    """The first run: APISIX kept a replaced Web BFF pod's address for its DNS record's TTL, past
    the pod's pause, and four calls failed."""
    config = yaml.safe_load((ROOT / "services/api-gateway/deploy/configmap.yaml").read_text())
    apisix = yaml.safe_load(config["data"]["config.yaml"])["apisix"]
    assert apisix["dns_resolver_valid"] * 3 < azure_platform.DRAIN_SECONDS


def services_by_name() -> dict[tuple[str, str], dict[str, Any]]:
    found = {}
    for kustomization in ROOT.glob("services/*/deploy/kustomization.yaml"):
        namespace = yaml.safe_load(kustomization.read_text())["namespace"]
        for path in kustomization.parent.glob("*.yaml"):
            for document in yaml.safe_load_all(path.read_text()):
                if document and document.get("kind") == "Service":
                    found[document["metadata"]["name"], namespace] = document
    return found


def test_every_gateway_route_reaches_a_service_through_one_stable_address() -> None:
    """The second run: even with APISIX's own lookups every 2 seconds, the cluster's DNS cache
    gave a stopped Web BFF pod's address 8 seconds after it stopped. An ordinary Service has one
    address, and a stopping pod leaves it at once. The headless ones stay for gRPC callers."""
    from scripts.setup.gateway_routes import load_routes

    services = services_by_name()
    checked = 0
    for route in load_routes().values():
        for node in route["upstream"]["nodes"]:
            name, namespace, *_ = node.split(":")[0].split(".")
            service = services.get((name, namespace))
            if service is None:  # Keycloak, the console and others not under services/
                continue
            checked += 1
            assert "clusterIP" not in service["spec"], node
            selector = service["spec"]["selector"]["app.kubernetes.io/name"]
            if route["upstream"].get("scheme") == "https":  # the gateway checks the name
                folder = f"services/{selector.removeprefix('windops-')}-service/deploy"
                certificate = yaml.safe_load((ROOT / folder / "certificate.yaml").read_text())
                assert node.split(":")[0] in certificate["spec"]["dnsNames"], node
            assert services[selector, namespace]["spec"]["clusterIP"] == "None"  # gRPC's own
    assert checked >= 4  # Web BFF twice, the devices' ingest and the sample caller
