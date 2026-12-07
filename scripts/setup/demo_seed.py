#!/usr/bin/env python3
"""Seed the demo: its roles, tenants, assets, devices and documents, and a fault case in each
demo tenant (SRS 11.4, M14.5). Safe to repeat.

Run `make identity-seed`, `make migrate` and `make services`, which loads the gateway's routes,
first. Then:

1. the seeds every demo needs, each safe to repeat: the demo users' roles, the tenants, the wind
   farms and turbines, a device credential for each, and the synthetic documents;
2. for each demo tenant, a turbine of its own replays a recorded fault scenario: its last two
   hours, with the fault well developed, sent through the gateway's device route as the device
   would, with the scenario's own link trouble. Nothing is tuned for it: the tenant's default
   rules, the detector and the case rules are the ones every tenant has. The detector is held off
   until the replay is in, then finds the fault and opens a case, and its investigation runs,
   rehearsed, until the case waits for a person's review;
3. the replayed turbine's device credential is revoked, as its device is gone: no live sample
   will come, so it is not counted as stale or silent.

A tenant whose demo turbine already has its case is left as it is. Investigations must be
rehearsed: a demo seed never pays for Claude.
"""

import dataclasses
import ssl
import subprocess
import sys
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import grpc
import httpx
from windops.asset.v1 import asset_pb2, asset_pb2_grpc
from windops.telemetry.v1 import telemetry_pb2, telemetry_pb2_grpc
from windops_simulator.fleet import DEMO_TURBINES
from windops_simulator.scenarios import SCENARIOS, run

from scripts.checks.fleet.asset import Caller, bootstrap, signing_key
from scripts.checks.fleet.fault_stream import send
from scripts.lib import settings
from scripts.lib.settings import KUBE_CONTEXT
from scripts.lib.tls_client import authority_file, blocking_channel, client_bundle
from scripts.setup.gateway_routes import port_forward
from scripts.setup.identity_seed import GATEWAY, NAMESPACE

REPOSITORY_SEEDS = ("authorization-seed", "tenant-seed", "asset-seed", "telemetry-devices",
                    "knowledge-seed")  # fmt: skip
APPLICATION = "windops-application"
ASSET_HOST = "windops-asset.windops-application.svc.cluster.local"
TELEMETRY_HOST = "windops-telemetry.windops-application.svc.cluster.local"
ADMIN = "demo-seed"
# Two hours with the fault well developed: enough history for the models to judge, and within a
# case's default evidence window.
REPLAY = timedelta(hours=2)
CASE_SECONDS = 900
REVIEW_SECONDS = 900
WAITING = ("pending_review",)
# A service may refuse calls for a while after a deploy: its breaker stays open 30 s.
SETTLING_SECONDS = 120
SETTLING_PAUSE = 10


@dataclass(frozen=True)
class DemoFault:
    tenant: str
    farm: str
    turbine: str
    name: str
    scenario: str


DEMO_FAULTS = (
    DemoFault("north-sea", "dogger-east", "dogger-east-t09", "Dogger East T09 (recorded fault)",
              "gearbox-temp-001"),
    DemoFault("atlas-wind", "atlas-ridge", "atlas-ridge-t09", "Atlas Ridge T09 (recorded fault)",
              "bearing-wear-001"),
)  # fmt: skip


def info(message: str) -> None:
    print(f"info - {message}", flush=True)


def investigations_allowed(mode: str) -> bool:
    """A demo seed never pays for Claude, and needs the rehearsal to take a case to review."""
    return mode == "rehearse"


def service_sql(deployment: str, statement: str, tenant: str) -> list[list[str]]:
    """One statement as the service's own login, in its pod, in one tenant: Minikube has a
    PostgreSQL pod to sign in at, but Azure does not, and takes only Entra logins (ADR 0063)."""
    result = subprocess.run(
        ["kubectl", "--context", KUBE_CONTEXT, "exec", "--stdin", f"deployment/{deployment}",
         f"--namespace={APPLICATION}", "--", "python", "-m", "windops_migrations", "sql",
         "--tenant", tenant],
        input=statement, capture_output=True, text=True, check=False,
    )  # fmt: skip
    if result.returncode != 0:
        raise RuntimeError(f"SQL in {deployment} failed: {result.stderr.strip()[-500:]}")
    return [line.split("|") for line in result.stdout.splitlines() if line]


def case_of(fault: DemoFault) -> tuple[str, str] | None:
    """The demo turbine's newest case that is not cancelled, as (case ID, status)."""
    found = service_sql(
        "windops-investigation",
        "SELECT case_id, status FROM cases "  # noqa: S608  # Our constants.
        f"WHERE tenant_id = '{fault.tenant}' AND turbine_id = '{fault.turbine}' "
        "AND status <> 'cancelled' ORDER BY created_at DESC LIMIT 1",
        fault.tenant,
    )
    return (found[0][0], found[0][1]) if found else None


def patient(caller: Caller, method: str, request: Any, tenant: str) -> Any:
    """A call as the seed's administrator, tried again while the service is unavailable, as
    services just deployed can be: their breakers open while their dependencies start."""
    deadline = time.monotonic() + SETTLING_SECONDS
    while True:
        try:
            return caller.call(method, request, ADMIN, tenant)
        except grpc.RpcError as error:
            if error.code() != grpc.StatusCode.UNAVAILABLE or time.monotonic() > deadline:
                raise
            info(f"{method} was unavailable ({error.details()}); trying again in "
                 f"{SETTLING_PAUSE} s")  # fmt: skip
            time.sleep(SETTLING_PAUSE)


def sibling(fault: DemoFault) -> Any:
    """A demo turbine in the same farm, for its place and model."""
    return next(t for t in DEMO_TURBINES if t.wind_farm_id == fault.farm)


def make_turbine(assets: Caller, fault: DemoFault) -> None:
    near = sibling(fault)
    try:
        patient(assets, "CreateTurbine", asset_pb2.CreateTurbineRequest(
            turbine_id=fault.turbine, wind_farm_id=fault.farm, name=fault.name,
            location=asset_pb2.Location(latitude=near.latitude + 0.05, longitude=near.longitude),
            model=asset_pb2.TurbineModel(manufacturer="WindOps Synthetic",
                                         model=f"WS-{near.rated_power_kw / 1000:.1f}-"
                                               f"{near.rotor_diameter_m:.0f}",
                                         rated_power_kw=near.rated_power_kw,
                                         rotor_diameter_m=near.rotor_diameter_m),
        ), fault.tenant)  # fmt: skip
    except grpc.RpcError as error:
        if error.code() != grpc.StatusCode.ALREADY_EXISTS:
            raise


def hold_detector(fault: DemoFault, hold: bool) -> None:
    """Keep the detector off the turbine while its history arrives, or let it look next pass."""
    value = "now() + interval '1 day'" if hold else "NULL"
    service_sql(
        "windops-fault-detection",
        "INSERT INTO turbine_watch (tenant_id, turbine_id, last_seen_at, last_evaluated_at) "  # noqa: S608  # Our constants.
        f"VALUES ('{fault.tenant}', '{fault.turbine}', now(), {value}) "
        # Seen now too: a row from an earlier, failed seed would be too old to stream.
        "ON CONFLICT (tenant_id, turbine_id) DO UPDATE SET last_seen_at = now(), "
        f"last_evaluated_at = {value}",
        fault.tenant,
    )


def deliveries(fault: DemoFault, end: datetime) -> list[Any]:
    """The scenario's last two hours on the demo turbine, ending now, as its device sends them."""
    base = SCENARIOS[fault.scenario]
    near = sibling(fault)
    spec = dataclasses.replace(
        base.turbines[0], tenant_id=fault.tenant, wind_farm_id=fault.farm,
        turbine_id=fault.turbine, latitude=near.latitude, longitude=near.longitude,
        rated_power_kw=near.rated_power_kw, rotor_diameter_m=near.rotor_diameter_m,
        offshore=near.offshore,
    )  # fmt: skip
    faults = tuple(dataclasses.replace(f, turbine_id=fault.turbine) for f in base.faults)
    scenario = dataclasses.replace(base, start=end - base.duration, turbines=(spec,), faults=faults)
    sent, _ = run(scenario)
    cutoff = end - REPLAY
    return [d.payload for d in sent if d.sent_at >= cutoff]


def replay(telemetry: Caller, fault: DemoFault) -> None:
    """Send the replay with a fresh device credential."""
    made = patient(
        telemetry, "CreateDeviceCredential",
        telemetry_pb2.CreateDeviceCredentialRequest(turbine_id=fault.turbine),
        fault.tenant,
    )  # fmt: skip
    items = deliveries(fault, datetime.now(UTC).replace(microsecond=0))
    context = ssl.create_default_context(cafile=authority_file())
    with port_forward(GATEWAY, NAMESPACE, 443) as port, httpx.Client(verify=context) as client:
        url = f"https://localhost:{port}/ingest/v1/samples"
        for first in range(0, len(items), 600):
            send(client, url, made.token, items[first : first + 600])
    info(f"{fault.turbine} replayed {fault.scenario}'s last two hours: {len(items)} deliveries")


def revoke_devices(telemetry: Caller, fault: DemoFault) -> int:
    """Revoke every working credential the demo turbine has: its device is gone."""
    listed = patient(
        telemetry, "ListDeviceCredentials",
        telemetry_pb2.ListDeviceCredentialsRequest(turbine_id=fault.turbine),
        fault.tenant,
    )  # fmt: skip
    working = [c.device_id for c in listed.credentials if not c.HasField("revoked_at")]
    for device in working:
        patient(
            telemetry, "RevokeDeviceCredential",
            telemetry_pb2.RevokeDeviceCredentialRequest(device_id=device),
            fault.tenant,
        )  # fmt: skip
    return len(working)


def wait_for(fault: DemoFault, statuses: Sequence[str] | None, seconds: int) -> tuple[str, str]:
    """Wait for the turbine's case, in one of these statuses if given."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        found = case_of(fault)
        if found and (statuses is None or found[1] in statuses):
            return found
        time.sleep(10)
    wanted = f"in {', '.join(statuses)} " if statuses else ""
    raise RuntimeError(f"{fault.turbine} has no case {wanted}after {seconds} s")


def seed_fault(assets: Caller, telemetry: Caller, fault: DemoFault) -> None:
    found = case_of(fault)
    if found:
        info(f"{fault.tenant} already has its demo case, {found[0]}, {found[1]}")
        revoke_devices(telemetry, fault)
        return
    make_turbine(assets, fault)
    hold_detector(fault, hold=True)
    replay(telemetry, fault)
    hold_detector(fault, hold=False)
    case_id, _ = wait_for(fault, None, CASE_SECONDS)
    info(f"the detector opened {case_id} on {fault.turbine}")
    case_id, status = wait_for(fault, WAITING, REVIEW_SECONDS)
    revoke_devices(telemetry, fault)
    print(f"{fault.tenant}: demo case {case_id} on {fault.turbine} is {status}", flush=True)


def run_seeds() -> None:
    for target in REPOSITORY_SEEDS:
        info(f"make {target}")
        result = subprocess.run(["make", "--no-print-directory", target], check=False)
        if result.returncode != 0:
            raise RuntimeError(f"make {target} failed")


def main(arguments: Sequence[str] = sys.argv[1:]) -> int:
    mode = settings.get("WINDOPS_INVESTIGATION_AGENTS")
    if not investigations_allowed(mode):
        print(
            f"WINDOPS_INVESTIGATION_AGENTS is {mode}. The demo seed runs investigations, and "
            "only rehearsed ones: set it to rehearse, then make config.",
            file=sys.stderr,
        )
        return 2
    try:
        if "--faults-only" not in arguments:
            run_seeds()
        key, bundle = signing_key(), client_bundle()
        for fault in DEMO_FAULTS:
            bootstrap(fault.tenant, ADMIN, "tenant-administrator")
        with (
            port_forward("deployment/windops-asset", APPLICATION, 50051) as asset_port,
            blocking_channel(asset_port, ASSET_HOST, bundle) as asset_channel,
            port_forward("deployment/windops-telemetry", APPLICATION, 50051) as telemetry_port,
            blocking_channel(telemetry_port, TELEMETRY_HOST, bundle) as telemetry_channel,
        ):
            assets = Caller(asset_pb2_grpc.AssetServiceStub(asset_channel), key)
            telemetry = Caller(telemetry_pb2_grpc.TelemetryServiceStub(telemetry_channel), key)
            for fault in DEMO_FAULTS:
                seed_fault(assets, telemetry, fault)
    except (RuntimeError, grpc.RpcError, subprocess.CalledProcessError) as error:
        print(f"Could not seed the demo: {error}", file=sys.stderr)
        return 1
    print("The demo is seeded: make smoke-test checks it")
    return 0


if __name__ == "__main__":
    sys.exit(main())
