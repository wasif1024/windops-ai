"""Every synchronous call between WindOps services is gRPC, or a recorded exception (GRP-001).

SRS 13.1 asks that all synchronous service-to-service calls use gRPC, or have an approved exception
record. Every address a service, MCP server or the simulator is given, in code, settings or
manifests, is read here: one naming another service over HTTP fails, unless it is the exception
an ADR records. Infrastructure, such as Keycloak, the collector and the data stores, is not a
WindOps service, and the gateway is the edge the devices use.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRS = (ROOT / "docs" / "srs.md").read_text()
SOURCES = ("services", "shared", "mcp-servers", "simulator", "infrastructure/kubernetes")
HTTP_HOST = re.compile(r"https?://(windops-[a-z0-9-]+)\.[a-z0-9-]+\.svc\.cluster\.local")
GRPC_ADDRESS = re.compile(r"(windops-[a-z0-9-]+)\.[a-z0-9-]+\.svc\.cluster\.local:50051")
# The one recorded exception: recordings in the providers' own HTTP formats (ADR 0044).
EXCEPTIONS = {"windops-evaluation": "docs/adr/0044-an-evaluation-tenant-on-recorded-providers.md"}


def services() -> set[str]:
    """The SRS 7.2 services' workload names."""
    table = SRS[SRS.index("### 7.2 Services") : SRS.index("### 7.3")]
    names = re.findall(r"^\| ([^|]+?) \|", table, re.MULTILINE)
    names = [n.removesuffix(" (new)") for n in names if n not in ("Service",) and set(n) - {"-"}]
    workload = {"API Gateway": "gateway", "Web BFF": "web-bff"}
    return {f"windops-{workload.get(n, n.lower().replace(' ', '-'))}" for n in names}


def files() -> list[Path]:
    found = [ROOT / ".env.example"]
    for source in SOURCES:
        for path in (ROOT / source).rglob("*"):
            if path.suffix in {".py", ".yaml", ".yml", ".env"} and ".venv" not in path.parts:
                found.append(path)
    return found


def test_the_srs_lists_23_services() -> None:
    assert len(services()) == 23


def test_no_service_calls_another_over_http_but_the_recorded_exception() -> None:
    called = {
        (host, str(path.relative_to(ROOT)))
        for path in files()
        for host in HTTP_HOST.findall(path.read_text(errors="ignore"))
    }
    # The gateway is the edge, which the simulator's devices reach as a device would.
    over_http = {(h, p) for h, p in called if h in services() and h != "windops-gateway"}
    unrecorded = {(h, p) for h, p in over_http if h not in EXCEPTIONS}
    assert unrecorded == set()


def test_each_exception_is_recorded_as_one() -> None:
    for adr in EXCEPTIONS.values():
        assert "GRP-001" in (ROOT / adr).read_text()


def test_service_addresses_are_grpc() -> None:
    settings = (ROOT / ".env.example").read_text()
    addresses = re.findall(r"^WINDOPS_[A-Z_]+_ADDRESS=(.+)$", settings, re.MULTILINE)
    assert len(addresses) >= 20
    for address in addresses:
        match = GRPC_ADDRESS.fullmatch(address)
        assert match and match.group(1) in services(), address
