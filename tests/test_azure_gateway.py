"""The way in on AKS: APISIX behind App Gateway's WAF, and the console (M15 step 4)."""

import datetime
import re
import ssl
import tempfile
from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts.setup import azure_gateway, azure_platform, azure_routes, gateway_routes

ROOT = Path(__file__).resolve().parents[1]
BICEP = ROOT / "infrastructure" / "azure" / "bicep"


def test_the_gateway_is_an_internal_load_balancer_at_app_gateways_backend_address() -> None:
    main = (BICEP / "main.bicep").read_text()
    default = re.search(r"param gatewayInternalIp string = '([^']+)'", main)
    assert default and default[1] == azure_gateway.INTERNAL_IP
    # In the nodes' subnet, which the internal load balancer takes its address from.
    data = (BICEP / "modules" / "data.bicep").read_text()
    assert "name: 'snet-aks'" in data and "addressPrefix: '10.40.4.0/22'" in data

    service = yaml.safe_load((ROOT / "services/api-gateway/deploy/service.yaml").read_text())
    service["metadata"]["namespace"] = "windops-system"
    patched = azure_gateway.internal_load_balancer(service)
    assert patched["spec"]["type"] == "LoadBalancer"
    annotations = patched["metadata"]["annotations"]
    assert annotations["service.beta.kubernetes.io/azure-load-balancer-internal"] == "true"
    assert annotations["service.beta.kubernetes.io/azure-load-balancer-ipv4"] == "10.40.7.250"
    # Only the HTTPS proxy port, as locally (API-001).
    assert [p["port"] for p in patched["spec"]["ports"]] == [443]
    other = {"kind": "Service", "metadata": {"name": "windops-web-bff"}, "spec": {}}
    assert azure_gateway.internal_load_balancer(other) == other


def test_the_deployed_gateway_service_is_the_internal_load_balancer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    outputs = {"keyVaultName": "kv", "tenantId": "t", "workloadClientIds": []}
    clients = dict.fromkeys(azure_platform.WORKLOADS, "00000000-0000-0000-0000-000000000000")
    monkeypatch.setattr(azure_platform, "client_ids", lambda _: clients)
    documents = azure_platform.service_documents(outputs, "acr", "0123456789ab")
    services = [d for d in documents if d["kind"] == "Service"]
    (gateway,) = [d for d in services if d["metadata"]["name"] == "windops-gateway"]
    assert gateway["spec"]["type"] == "LoadBalancer"
    others = [d for d in services if d is not gateway]
    assert others and all(d["spec"].get("type", "ClusterIP") == "ClusterIP" for d in others)


def test_app_gateway_reaches_apisix_by_a_name_its_certificate_and_sni_both_hold() -> None:
    compute = (BICEP / "modules" / "compute.bicep").read_text()
    host = re.search(r"var gatewayHostName = '([^']+)'", compute)
    assert host
    certificate = yaml.safe_load(
        (ROOT / "services/api-gateway/deploy/certificate.yaml").read_text()
    )
    assert host[1] in certificate["spec"]["dnsNames"]
    assert host[1] in gateway_routes.SERVER_NAMES
    assert set(gateway_routes.SERVER_NAMES) <= set(certificate["spec"]["dnsNames"])


def test_the_routes_are_loaded_in_a_process_that_names_azure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, Any] = {}

    class Done:
        returncode = 0

    def run(command: list[str], **options: Any) -> Done:
        seen["command"], seen["env"] = command, options["env"]
        return Done()

    monkeypatch.setattr("subprocess.run", run)
    azure_gateway.load_routes("kv", "aks-context", "https://windops.example")
    assert seen["command"][-2:] == ["scripts.setup.azure_routes", "kv"]
    assert seen["env"]["WINDOPS_KUBE_CONTEXT"] == "aks-context"
    assert seen["env"]["WINDOPS_PUBLIC_URL"] == "https://windops.example"
    assert seen["env"]["WINDOPS_ALLOWED_ORIGINS"] == "https://windops.example"


def test_azure_loads_the_routes_with_the_admin_key_from_key_vault(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    used: list[str] = []
    monkeypatch.setattr(azure_routes, "az", lambda *arguments: "the-key\n")

    def apply_all(key: str) -> int:
        used.append(key)
        return 0

    monkeypatch.setattr(gateway_routes, "apply_all", apply_all)
    assert azure_routes.main(["kv"]) == 0
    assert used == ["the-key"]


def test_the_admin_key_is_one_the_gateways_secret_provider_class_reads() -> None:
    documents = yaml.safe_load_all(
        (ROOT / "infrastructure/kubernetes/overlays/azure/workload-identity.yaml").read_text()
    )
    (spc,) = [d for d in documents if d and d["kind"] == "SecretProviderClass"
              and d["metadata"]["name"] == "windops-gateway"]  # fmt: skip
    assert azure_gateway.ADMIN_KEY in spc["spec"]["parameters"]["objects"]
    assert azure_platform.provided_elsewhere(azure_gateway.ADMIN_KEY)


def test_a_self_signed_certificate_is_trusted_as_its_own_anchor() -> None:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "windops.example")])
    now = datetime.datetime.now(datetime.UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name).issuer_name(name).public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now).not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName("windops.example")]), False)
        .sign(key, hashes.SHA256())
    )  # fmt: skip
    pem = certificate.public_bytes(serialization.Encoding.PEM).decode()
    key_pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    assert handshake(azure_gateway.trusting(pem), pem, key_pem, "windops.example") is None
    # Another name is still refused: it is trusted for its own address only.
    assert handshake(azure_gateway.trusting(pem), pem, key_pem, "other.example") is not None


def handshake(client: ssl.SSLContext, cert: str, key: str, name: str) -> str | None:
    """A TLS handshake in memory: None when it succeeds, else why it failed."""
    with tempfile.TemporaryDirectory() as directory:
        cert_file, key_file = Path(directory) / "c.pem", Path(directory) / "k.pem"
        cert_file.write_text(cert)
        key_file.write_text(key)
        server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        server.load_cert_chain(cert_file, key_file)
    pipes = [ssl.MemoryBIO() for _ in range(4)]
    near = client.wrap_bio(pipes[0], pipes[1], server_hostname=name)
    far = server.wrap_bio(pipes[2], pipes[3], server_side=True)
    for _ in range(20):
        done = 0
        for side in (near, far):
            try:
                side.do_handshake()
                done += 1
            except ssl.SSLWantReadError:
                pass
            except ssl.SSLError as error:
                return str(error)
        pipes[2].write(pipes[1].read())
        pipes[0].write(pipes[3].read())
        if done == 2:
            return None
    return "no handshake"


def test_prove_goes_in_through_the_public_address_last() -> None:
    source = (ROOT / "scripts/setup/azure_platform.py").read_text()
    start = source.index("def deploy_platform(")
    deploy = source[start : source.index("# ---", start)]
    assert deploy.index("ensure_admin_key(") < deploy.index("apply(context, services)")
    assert deploy.index("apply(context, services)") < deploy.index("azure_gateway.load_routes(")
    prove = source[source.index("def prove_platform(") :]
    assert prove.index("prove_network(") < prove.index("azure_gateway.prove_edge(")
    pipeline = (ROOT / "infrastructure/azure/pipelines/azure-pipelines.yml").read_text()
    for path in ("scripts/setup/azure_gateway.py", "scripts/setup/azure_routes.py",
                 "scripts/setup/gateway_routes.py", "infrastructure/gateway/routes"):  # fmt: skip
        assert f"- {path}" in pipeline, path
