"""Backups of PostgreSQL and Qdrant: scheduled, safe, and restorable (DAT-003, ADR 0055)."""

import hashlib
import json
import re
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts.setup import backup

ROOT = Path(__file__).resolve().parent.parent
IMAGE_DIRECTORY = ROOT / "infrastructure" / "docker" / "backup"
POSTGRES = ROOT / "infrastructure" / "data" / "postgres" / "postgres.yaml"


def render(path: Path) -> list[dict[str, Any]]:
    result = subprocess.run(
        ["kubectl", "kustomize", str(path)], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stderr
    return [document for document in yaml.safe_load_all(result.stdout) if document]


@pytest.fixture(scope="module")
def data_tier() -> list[dict[str, Any]]:
    return render(ROOT / "infrastructure" / "kubernetes" / "base" / "data")


@pytest.fixture(scope="module")
def cronjob(data_tier: list[dict[str, Any]]) -> dict[str, Any]:
    return next(d for d in data_tier if d["kind"] == "CronJob")


def pod(cronjob: dict[str, Any]) -> dict[str, Any]:
    spec: dict[str, Any] = cronjob["spec"]["jobTemplate"]["spec"]["template"]["spec"]
    return spec


def test_backups_run_nightly_one_at_a_time(cronjob: dict[str, Any]) -> None:
    spec = cronjob["spec"]
    assert cronjob["metadata"]["namespace"] == "windops-data"
    assert spec["schedule"] == "0 2 * * *"
    assert spec["timeZone"] == "Etc/UTC"
    assert spec["concurrencyPolicy"] == "Forbid"
    assert spec["jobTemplate"]["spec"]["backoffLimit"] == 0


def test_backups_go_to_a_volume_of_their_own(
    cronjob: dict[str, Any], data_tier: list[dict[str, Any]]
) -> None:
    volumes = {v["name"]: v for v in pod(cronjob)["volumes"]}
    claim = volumes["backups"]["persistentVolumeClaim"]["claimName"]
    assert claim == backup.VOLUME
    assert any(
        d["kind"] == "PersistentVolumeClaim" and d["metadata"]["name"] == claim for d in data_tier
    )


def test_the_job_reads_only_the_ca_never_a_servers_key(cronjob: dict[str, Any]) -> None:
    for volume in pod(cronjob)["volumes"]:
        if "secret" in volume:
            keys = [item["key"] for item in volume["secret"]["items"]]
            assert "tls.key" not in keys
            if volume["secret"]["secretName"].endswith("-tls"):
                assert keys == ["ca.crt"]
    container = pod(cronjob)["containers"][0]
    env = {e["name"]: e.get("value") for e in container["env"]}
    assert env["PGSSLMODE"] == "verify-full"
    assert env["QDRANT_URL"].startswith("https://")
    assert not any("secretKeyRef" in (e.get("valueFrom") or {}) for e in container["env"])


def test_the_job_is_restricted_and_limited(cronjob: dict[str, Any]) -> None:
    spec = pod(cronjob)
    assert spec["automountServiceAccountToken"] is False
    assert spec["securityContext"]["runAsNonRoot"] is True
    assert spec["securityContext"]["seccompProfile"]["type"] == "RuntimeDefault"
    container = spec["containers"][0]
    assert container["image"] == "localhost:5000/windops-backup:local"
    assert container["securityContext"]["readOnlyRootFilesystem"] is True
    assert container["securityContext"]["capabilities"]["drop"] == ["ALL"]
    assert container["resources"]["limits"]["memory"]
    readonly = {m["name"] for m in container["volumeMounts"] if m.get("readOnly")}
    assert {"postgres", "qdrant", "ca"} <= readonly


def test_the_network_lets_the_job_reach_both_stores_and_nothing_else() -> None:
    documents = render(ROOT / "infrastructure" / "kubernetes" / "base" / "network")
    policy = next(d for d in documents if d["metadata"]["name"] == "windops-backup")
    reached = {
        (rule["toEndpoints"][0]["matchLabels"]["app.kubernetes.io/name"],
         rule["toPorts"][0]["ports"][0]["port"])
        for rule in policy["spec"]["egress"]
    }  # fmt: skip
    assert reached == {("windops-postgres", "5432"), ("windops-qdrant", "6333")}
    assert "ingress" not in policy["spec"] or not policy["spec"]["ingress"]


def test_the_image_is_the_servers_own_so_pg_dump_matches_it() -> None:
    server = re.search(r"image: (postgres:\S+)", POSTGRES.read_text())
    assert server
    dockerfile = (IMAGE_DIRECTORY / "Dockerfile").read_text()
    assert f"FROM {server.group(1)}\n" in dockerfile
    for package in re.findall(r"apk add --no-cache (.+)", dockerfile)[0].split():
        assert re.fullmatch(r"[a-z0-9-]+=[0-9][\w.]*-r\d+", package), f"{package} is not pinned"
    assert "USER 70:70" in dockerfile


def script(name: str) -> str:
    return (IMAGE_DIRECTORY / name).read_text()


def test_a_backup_is_named_only_once_it_is_whole() -> None:
    text = script("backup.sh")
    assert 'partial="$root/$name.partial"' in text
    assert text.index("SHA256SUMS") < text.index('mv "$partial" "$root/$name"')
    # Qdrant's own copy of each snapshot is removed, or it fills Qdrant's volume.
    assert "-X DELETE" in text


def test_a_restore_checks_every_file_before_it_changes_anything() -> None:
    text = script("restore.sh")
    assert text.index("sha256sum -c") < text.index("pg_restore")
    assert "--single-transaction" in text and "--exit-on-error" in text


def test_a_verification_never_touches_what_is_live() -> None:
    text = script("verify.sh")
    assert "RESTORE_SUFFIX=$suffix windops-restore" in text
    assert text.count("DROP DATABASE") == 1 and '"$database$suffix"' in text
    assert "-X DELETE" in text and '"/collections/$collection$suffix' in text


def test_backups_copied_off_the_node_are_never_committed() -> None:
    assert "/backups/" in (ROOT / ".gitignore").read_text().splitlines()


def test_a_damaged_copy_is_found(tmp_path: Path) -> None:
    (tmp_path / "postgres").mkdir()
    dump = tmp_path / "postgres" / "windops_asset.dump"
    dump.write_bytes(b"data")
    digest = hashlib.sha256(b"data").hexdigest()
    (tmp_path / "SHA256SUMS").write_text(f"{digest}  ./postgres/windops_asset.dump\n")
    assert backup.checksums_match(tmp_path)
    dump.write_bytes(b"datx")
    assert not backup.checksums_match(tmp_path)


def test_a_restore_pauses_exactly_the_services_whose_data_it_replaces() -> None:
    assert backup.users_of(["windops_asset", "windops_mcp_postgres"]) == [
        "windops-asset",
        "windops-mcp-postgres",
    ]
    assert backup.users_of(["knowledge_text_embedding_3_large_3072"]) == ["windops-knowledge"]
    assert "windops-admin" in backup.users_of(["windops_admin"])  # matches no Deployment


def test_jobs_run_from_the_cronjobs_own_template(
    cronjob: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(backup, "kubectl", lambda *a, **k: json.dumps(cronjob))
    job = backup.job_manifest("windops-restore-1", ["windops-restore", "20261202T020000Z"])
    spec = job["spec"]["template"]["spec"]
    assert spec["containers"][0]["command"] == ["windops-restore", "20261202T020000Z"]
    assert spec["volumes"] == pod(cronjob)["volumes"]
    assert job["metadata"]["labels"]["app.kubernetes.io/name"] == "windops-backup"


def makefile_target(name: str) -> str:
    match = re.search(rf"^{name}:.*?(?=^\S)", (ROOT / "Makefile").read_text(), re.M | re.S)
    assert match, name
    return match.group(0)


@pytest.mark.parametrize(
    ("target", "command"),
    [
        ("backup", "scripts.setup.backup backup"),
        ("backups", "scripts.setup.backup list"),
        ("restore", "scripts.setup.backup restore"),
        ("backup-check", "scripts.checks.data.backup"),
    ],
)
def test_the_commands_exist(target: str, command: str) -> None:
    assert command in makefile_target(target)
