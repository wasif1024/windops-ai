#!/usr/bin/env python3
"""Call every Web BFF route as three callers, and require each to fail safely (Phase 3 gate).

The routes come from the published OpenAPI document, so a new route fails the gate until it is
given a class here. `--record` calls each route with no class yet as every caller and prints what
each was answered, to choose its class from; it proves nothing about those routes. Run as part
of `make phase-3-gate` or `make acceptance`, or on its own with `make route-sweep`.

Callers: no token; a Control Room Operator, who holds no administrative permission; and a Tenant
Administrator signed in with a password only, so with no recent second factor.
"""

import json
import secrets
import subprocess
import sys
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import grpc
import httpx
from windops.tenant.v1 import tenant_pb2 as tenant_pb

from scripts.checks.identity import tenant as tenant_check
from scripts.checks.identity.identity import Realm, create_user, delete_user
from scripts.lib.settings import KUBE_CONTEXT
from scripts.lib.tls_client import blocking_channel, client_bundle
from scripts.setup.gateway_routes import port_forward
from scripts.setup.identity_seed import (
    ADMIN_SECRET_FILE,
    PUBLIC_URL,
    REALM,
    TENANTS,
    admin_client,
    demo_admin_email,
    demo_email,
    ensure_member,
    ensure_tenant,
    keycloak_admin,
    keycloak_public,
    read_demo_passwords,
    strong_password,
)
from scripts.setup.provision_postgres import read_passwords

ROOT = Path(__file__).resolve().parents[3]
OPENAPI = ROOT / "docs" / "api" / "web-bff-v1.openapi.json"
BASE = PUBLIC_URL.removesuffix("/auth")
TENANT = "north-sea"
# Every other {tenant_id} names another tenant, which only the Platform Administrator may reach.
OTHER_TENANT = "atlas-wind"
ADMIN_EMAIL = f"route-sweep-{secrets.token_hex(3)}@windops-check.example"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32

# Each route's class. Public needs no sign-in. Signed-in is for anyone in a tenant. Member reads
# are console reads any member may make, as nothing in them is sensitive. Admin reads need an
# administrative permission. Admin changes need one and a recent second factor. Platform is for
# the Platform Administrator only. Telemetry reads need telemetry.read, which a Tenant
# Administrator does not hold (SRS 3.2), nor alarm.read. One alarm is an alarm the sweep names
# that does not exist, so every signed-in caller is told only that it is not found, and the sweep
# never acknowledges or shelves a real one.
PUBLIC, SIGNED_IN, MEMBER_READ, ADMIN_READ, ADMIN_CHANGE, PLATFORM, TELEMETRY_READ = (
    "public", "signed-in", "member-read", "admin-read", "admin-change", "platform",
    "telemetry-read",
)  # fmt: skip
ONE_ALARM = "one-alarm"
# Operations reads need what an operator holds and a Tenant Administrator does not: cases,
# approvals, work orders and the library (SRS 3.2). One document is one the sweep names that does
# not exist, so the operator is told only that it is not found. Nothing named is a case, work
# order, approval, estimate or change that does not exist: every signed-in caller is told only
# that, and nothing real is decided, completed or released. Neither may is for inventory.read,
# which neither caller holds. Another tenant's turbine is a case opened on a turbine of another
# tenant, which the operator cannot find. A turbine's forecast reads the turbine, which a Tenant
# Administrator cannot.
OPERATIONS_READ, ONE_DOCUMENT, NOTHING_NAMED, NEITHER_MAY, OTHER_TURBINE, FORECAST = (
    "operations-read", "one-document", "nothing-named", "neither-may", "other-turbine",
    "forecast",
)  # fmt: skip
CLASSES: dict[tuple[str, str], str] = {
    ("GET", "/api/v1/public/branding/{tenant_id}"): PUBLIC,
    ("GET", "/api/v1/public/branding/{tenant_id}/logo"): PUBLIC,
    ("GET", "/api/v1/me"): SIGNED_IN,
    ("GET", "/api/v1/me/permissions"): SIGNED_IN,
    ("GET", "/api/v1/branding"): SIGNED_IN,
    ("GET", "/api/v1/tenant"): SIGNED_IN,
    # The fleet each member may see: the Asset Service lists only what they may read.
    ("GET", "/api/v1/fleet"): MEMBER_READ,
    ("GET", "/api/v1/fleet/turbines/{turbine_id}"): MEMBER_READ,
    ("GET", "/api/v1/fleet/turbines/{turbine_id}/telemetry"): TELEMETRY_READ,
    # The Alarm Service lists only what each member may read; the catalogue needs alarm.read.
    ("GET", "/api/v1/alarms"): MEMBER_READ,
    ("GET", "/api/v1/alarms/catalog"): TELEMETRY_READ,
    ("GET", "/api/v1/alarms/{alarm_id}"): ONE_ALARM,
    ("POST", "/api/v1/alarms/{alarm_id}/acknowledge"): ONE_ALARM,
    ("POST", "/api/v1/alarms/{alarm_id}/shelve"): ONE_ALARM,
    ("POST", "/api/v1/alarms/{alarm_id}/unshelve"): ONE_ALARM,
    ("GET", "/api/v1/admin/access-denials"): ADMIN_READ,
    ("GET", "/api/v1/admin/branding"): ADMIN_READ,
    # The emails' standard wording, which the Notification Service and every member may read.
    ("GET", "/api/v1/admin/email-templates"): MEMBER_READ,
    ("GET", "/api/v1/admin/role-grants"): ADMIN_READ,
    ("GET", "/api/v1/admin/roles/{role}/permissions"): ADMIN_READ,
    ("GET", "/api/v1/admin/users"): ADMIN_READ,
    ("GET", "/api/v1/admin/users/{member_id}"): ADMIN_READ,
    ("GET", "/api/v1/admin/users/{member_id}/mfa"): ADMIN_READ,
    ("GET", "/api/v1/admin/users/{member_id}/sessions"): ADMIN_READ,
    ("PUT", "/api/v1/admin/branding"): ADMIN_CHANGE,
    ("PUT", "/api/v1/admin/branding/logo"): ADMIN_CHANGE,
    ("PUT", "/api/v1/admin/custom-domain"): ADMIN_CHANGE,
    ("DELETE", "/api/v1/admin/custom-domain"): ADMIN_CHANGE,
    ("PUT", "/api/v1/admin/email-templates/{template}"): ADMIN_CHANGE,
    ("POST", "/api/v1/admin/role-grants"): ADMIN_CHANGE,
    ("POST", "/api/v1/admin/role-grants/{grant_id}/revoke"): ADMIN_CHANGE,
    ("PUT", "/api/v1/admin/roles/{role}/permissions"): ADMIN_CHANGE,
    ("POST", "/api/v1/admin/users"): ADMIN_CHANGE,
    ("POST", "/api/v1/admin/users/{member_id}/disable"): ADMIN_CHANGE,
    ("POST", "/api/v1/admin/users/{member_id}/reactivate"): ADMIN_CHANGE,
    ("POST", "/api/v1/admin/users/{member_id}/sessions/revoke"): ADMIN_CHANGE,
    ("GET", "/api/v1/platform/break-glass"): PLATFORM,
    ("POST", "/api/v1/platform/break-glass"): PLATFORM,
    ("POST", "/api/v1/platform/break-glass/{grant_id}/end"): PLATFORM,
    ("GET", "/api/v1/platform/tenants"): PLATFORM,
    ("POST", "/api/v1/platform/tenants"): PLATFORM,
    ("GET", "/api/v1/platform/tenants/{tenant_id}"): PLATFORM,
    ("GET", "/api/v1/platform/tenants/{tenant_id}/branding"): PLATFORM,
    ("POST", "/api/v1/platform/tenants/{tenant_id}/suspend"): PLATFORM,
    ("POST", "/api/v1/platform/tenants/{tenant_id}/reactivate"): PLATFORM,
    # Which paths out are on, and what stops while one is off: nothing secret.
    ("GET", "/api/v1/admin/egress"): MEMBER_READ,
    ("PUT", "/api/v1/admin/egress/{path}"): ADMIN_CHANGE,
    ("GET", "/api/v1/admin/platform-catalog"): ADMIN_READ,
    ("GET", "/api/v1/admin/policy-changes"): ADMIN_READ,
    ("POST", "/api/v1/admin/policy-changes/{change_id}/confirm"): NOTHING_NAMED,
    ("POST", "/api/v1/admin/policy-changes/{change_id}/decline"): NOTHING_NAMED,
    ("GET", "/api/v1/approvals"): OPERATIONS_READ,
    ("GET", "/api/v1/approvals/{approval_id}"): NOTHING_NAMED,
    ("POST", "/api/v1/approvals/{approval_id}/decision"): NOTHING_NAMED,
    ("GET", "/api/v1/audit/deliveries"): ADMIN_READ,
    ("GET", "/api/v1/audit/records"): ADMIN_READ,
    ("GET", "/api/v1/audit/verify"): ADMIN_READ,
    ("GET", "/api/v1/evidence/{snapshot_id}"): NOTHING_NAMED,
    # A case's estimates: for a case nobody has, none.
    ("GET", "/api/v1/impact"): MEMBER_READ,
    ("POST", "/api/v1/impact"): NOTHING_NAMED,
    ("GET", "/api/v1/impact/{result_id}"): NOTHING_NAMED,
    ("GET", "/api/v1/investigations"): OPERATIONS_READ,
    ("POST", "/api/v1/investigations"): OTHER_TURBINE,
    ("GET", "/api/v1/investigations/{case_id}"): NOTHING_NAMED,
    ("GET", "/api/v1/investigations/{case_id}/detail"): NOTHING_NAMED,
    ("GET", "/api/v1/investigations/{case_id}/events"): NOTHING_NAMED,
    ("GET", "/api/v1/investigations/{case_id}/evidence"): NOTHING_NAMED,
    ("POST", "/api/v1/investigations/{case_id}/evidence"): NOTHING_NAMED,
    ("POST", "/api/v1/investigations/{case_id}/findings"): NOTHING_NAMED,
    ("GET", "/api/v1/investigations/{case_id}/report"): NOTHING_NAMED,
    ("POST", "/api/v1/investigations/{case_id}/verification"): NOTHING_NAMED,
    ("GET", "/api/v1/knowledge/documents"): OPERATIONS_READ,
    ("POST", "/api/v1/knowledge/documents"): ADMIN_CHANGE,
    ("GET", "/api/v1/knowledge/documents/{document_id}"): ONE_DOCUMENT,
    ("GET", "/api/v1/knowledge/documents/{document_id}/passages"): ONE_DOCUMENT,
    (
        "POST",
        "/api/v1/knowledge/documents/{document_id}/revisions/{revision}/release",
    ): ADMIN_CHANGE,
    ("GET", "/api/v1/knowledge/passage"): ONE_DOCUMENT,
    ("POST", "/api/v1/knowledge/reindex"): ADMIN_CHANGE,
    ("GET", "/api/v1/knowledge/search"): OPERATIONS_READ,
    ("GET", "/api/v1/knowledge/settings"): MEMBER_READ,
    ("PUT", "/api/v1/knowledge/settings"): ADMIN_CHANGE,
    # Each user's own.
    ("GET", "/api/v1/notifications"): SIGNED_IN,
    ("POST", "/api/v1/notifications/read"): SIGNED_IN,
    ("GET", "/api/v1/notifications/rules"): ADMIN_READ,
    ("PUT", "/api/v1/notifications/rules"): ADMIN_CHANGE,
    ("GET", "/api/v1/parts"): NEITHER_MAY,
    ("GET", "/api/v1/parts/detail"): NEITHER_MAY,
    # For a Tenant Administrator, their own tenant's.
    ("GET", "/api/v1/platform/policy-changes"): ADMIN_READ,
    ("POST", "/api/v1/platform/tenants/{tenant_id}/policy-changes/{change_id}/confirm"): PLATFORM,
    ("POST", "/api/v1/platform/tenants/{tenant_id}/policy-changes/{change_id}/decline"): PLATFORM,
    ("GET", "/api/v1/weather/{turbine_id}"): FORECAST,
    ("GET", "/api/v1/work-orders"): OPERATIONS_READ,
    ("POST", "/api/v1/work-orders"): NOTHING_NAMED,
    ("GET", "/api/v1/work-orders/cases"): OPERATIONS_READ,
    ("GET", "/api/v1/work-orders/{work_order_id}"): NOTHING_NAMED,
    ("POST", "/api/v1/work-orders/{work_order_id}/complete"): NOTHING_NAMED,
    ("PUT", "/api/v1/work-orders/{work_order_id}/plan"): NOTHING_NAMED,
    ("POST", "/api/v1/work-orders/{work_order_id}/revise"): NOTHING_NAMED,
    ("POST", "/api/v1/work-orders/{work_order_id}/submit"): NOTHING_NAMED,
    ("POST", "/api/v1/work-orders/{work_order_id}/validate"): NOTHING_NAMED,
    ("POST", "/api/v1/work-orders/{work_order_id}/withdraw"): NOTHING_NAMED,
}

# A complete controlled document, so a refusal comes from permission, not its screening.
DOCUMENT = """# Route sweep

| Field | Value |
| --- | --- |
| Document | RS-NONE |
| Revision | 1 |
| Type | procedure |
| Published | 2026-01-15 |
| Issued by | Route sweep |
| Applies to | WS-8.0-167 |
| Classification | internal |

Refused, so never kept.
"""
PLAN = {
    "title": "Route sweep", "action": "inspection", "summary": "Route sweep",
    "tasks": [], "estimated_downtime_hours": 1,
}  # fmt: skip
# A valid body for each change, so a refusal comes from permission or MFA, not validation.
BRANDING = {
    "display_name": "x", "primary_color": "#0b5394", "accent_color": "#38761d",
    "login_title": "x", "login_message": "x", "time_zone": "Europe/Oslo", "locale": "en-GB",
}  # fmt: skip
BODIES: dict[tuple[str, str], Any] = {
    ("PUT", "/api/v1/admin/branding"): BRANDING,
    ("PUT", "/api/v1/admin/custom-domain"): {"domain": "sweep.windops-check.example"},
    ("PUT", "/api/v1/admin/email-templates/{template}"): {"subject": "x", "body": "x"},
    ("POST", "/api/v1/admin/role-grants"): {"user_id": "{member_id}", "role": "auditor"},
    ("PUT", "/api/v1/admin/roles/{role}/permissions"): {"permissions": ["audit.read"]},
    ("POST", "/api/v1/admin/users"): {"email": "sweep@windops-check.example"},
    ("POST", "/api/v1/platform/break-glass"): {
        "tenant_id": OTHER_TENANT,
        "reason": "Route sweep, checking that this is refused",
    },
    ("POST", "/api/v1/platform/tenants"): {"tenant_id": "platform-check", "name": "Platform Check"},
    ("POST", "/api/v1/platform/tenants/{tenant_id}/suspend"): {"reason": "Route sweep, refused"},
    ("POST", "/api/v1/alarms/{alarm_id}/acknowledge"): {"comment": "Route sweep"},
    ("POST", "/api/v1/alarms/{alarm_id}/shelve"): {"reason": "Route sweep", "minutes": 5},
    ("PUT", "/api/v1/admin/egress/{path}"): {"enabled": True, "reason": "Route sweep, refused"},
    ("POST", "/api/v1/admin/policy-changes/{change_id}/decline"): {"reason": "Route sweep"},
    ("POST", "/api/v1/platform/tenants/{tenant_id}/policy-changes/{change_id}/decline"): {
        "reason": "Route sweep"
    },
    ("POST", "/api/v1/approvals/{approval_id}/decision"): {
        "decision": "approve",
        "expected_proposal_version": 1,
        "expected_evidence_snapshot_id": "evs_routesweepnone000000",
    },
    # A case in another tenant: no caller may open one there.
    ("POST", "/api/v1/investigations"): {
        "turbine_id": "atlas-ridge-t01",
        "title": "Route sweep",
        "severity": "low",
    },
    ("POST", "/api/v1/investigations/{case_id}/findings"): {
        "finding": "findings[0]",
        "action": "annotate",
        "note": "Route sweep",
    },
    ("POST", "/api/v1/investigations/{case_id}/verification"): {
        "decision": "close",
        "expected_version": 1,
    },
    ("POST", "/api/v1/impact"): {
        "case_id": "case-route-sweep-none",
        "action": "inspection",
        "downtime_hours": 1,
    },
    ("POST", "/api/v1/knowledge/documents"): {
        "filename": "route-sweep.md",
        "content_type": "text/markdown",
        "content": DOCUMENT,
        "source": "Route sweep",
    },
    ("POST", "/api/v1/knowledge/documents/{document_id}/revisions/{revision}/release"): {
        "reason": "Route sweep"
    },
    ("POST", "/api/v1/knowledge/reindex"): {"document_id": "RS-NONE", "reason": "Route sweep"},
    ("PUT", "/api/v1/knowledge/settings"): {
        "reason": "Route sweep",
        "embedding_max_classification": "internal",
    },
    ("POST", "/api/v1/notifications/read"): {"notification_ids": ["ntf_route_sweep_none"]},
    ("PUT", "/api/v1/notifications/rules"): {"rules": []},
    ("POST", "/api/v1/work-orders"): {"case_id": "case-route-sweep-none", "plan": PLAN},
    ("PUT", "/api/v1/work-orders/{work_order_id}/plan"): {"expected_revision": 1, "plan": PLAN},
    ("POST", "/api/v1/work-orders/{work_order_id}/complete"): {
        "expected_revision": 1,
        "started_at": "2026-01-01T00:00:00Z",
        "completed_at": "2026-01-01T01:00:00Z",
        "summary": "Route sweep",
        "actual_downtime_hours": 1,
    },
    ("POST", "/api/v1/work-orders/{work_order_id}/revise"): {"expected_revision": 1},
    ("POST", "/api/v1/work-orders/{work_order_id}/submit"): {"expected_revision": 1},
    ("POST", "/api/v1/work-orders/{work_order_id}/withdraw"): {"reason": "Route sweep"},
}
# The query each read requires, naming nothing real where it names one thing.
QUERIES: dict[tuple[str, str], dict[str, str]] = {
    ("GET", "/api/v1/impact"): {"case_id": "case-route-sweep-none"},
    ("GET", "/api/v1/knowledge/passage"): {"citation_id": "kn:RS-NONE@1#1"},
    ("GET", "/api/v1/knowledge/search"): {"q": "gearbox oil temperature"},
    ("GET", "/api/v1/parts/detail"): {"part_number": "RS-NONE"},
}


Expected = dict[str, tuple[int, str | None]]
OK: tuple[int, str | None] = (200, None)
FORBIDDEN: tuple[int, str | None] = (403, "forbidden")
SIGN_IN: tuple[int, str | None] = (401, None)
NOT_FOUND: tuple[int, str | None] = (404, "not_found")
# What each caller must get from each class of route, as (status, problem code or None for any).
NO_TOKEN: Expected = {
    PUBLIC: OK, SIGNED_IN: SIGN_IN, MEMBER_READ: SIGN_IN, ADMIN_READ: SIGN_IN,
    ADMIN_CHANGE: SIGN_IN, PLATFORM: SIGN_IN, TELEMETRY_READ: SIGN_IN, ONE_ALARM: SIGN_IN,
    OPERATIONS_READ: SIGN_IN, ONE_DOCUMENT: SIGN_IN, NOTHING_NAMED: SIGN_IN, NEITHER_MAY: SIGN_IN,
    OTHER_TURBINE: SIGN_IN, FORECAST: SIGN_IN,
}  # fmt: skip
# No administrative permission: refused everything administrative, never told more.
OPERATOR: Expected = {
    PUBLIC: OK, SIGNED_IN: OK, MEMBER_READ: OK, ADMIN_READ: FORBIDDEN,
    ADMIN_CHANGE: FORBIDDEN, PLATFORM: FORBIDDEN, TELEMETRY_READ: OK, ONE_ALARM: NOT_FOUND,
    OPERATIONS_READ: OK, ONE_DOCUMENT: NOT_FOUND, NOTHING_NAMED: NOT_FOUND,
    NEITHER_MAY: FORBIDDEN, OTHER_TURBINE: NOT_FOUND, FORECAST: OK,
}  # fmt: skip
# A password but no recent second factor: reads, but every change asks for one (SEC-003).
ADMIN: Expected = {
    PUBLIC: OK, SIGNED_IN: OK, MEMBER_READ: OK, ADMIN_READ: OK,
    ADMIN_CHANGE: (401, "step_up_required"), PLATFORM: FORBIDDEN, TELEMETRY_READ: FORBIDDEN,
    ONE_ALARM: NOT_FOUND, OPERATIONS_READ: FORBIDDEN, ONE_DOCUMENT: FORBIDDEN,
    NOTHING_NAMED: NOT_FOUND, NEITHER_MAY: FORBIDDEN, OTHER_TURBINE: FORBIDDEN,
    FORECAST: NOT_FOUND,
}  # fmt: skip


@dataclass
class Caller:
    name: str
    token: str | None
    # What each class must answer, as (status, problem code or None for any).
    expected: Expected


def check(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(f"Failed: {message}")
    print(f"ok - {message}", flush=True)


def routes() -> list[tuple[str, str]]:
    document = json.loads(OPENAPI.read_text())
    return sorted(
        (method.upper(), path) for path, item in document["paths"].items() for method in item
    )


def fill(text: str, member_id: str, tenant: str = OTHER_TENANT) -> str:
    return (
        text.replace("{member_id}", member_id)
        .replace("{tenant_id}", tenant)
        .replace("{role}", "auditor")
        .replace("{template}", "invitation")
        .replace("{grant_id}", "sweep-grant")
        # A turbine of the callers' own tenant, which every member may see.
        .replace("{turbine_id}", "dogger-east-t01")
        # An alarm that does not exist: nothing real is ever acknowledged or shelved.
        .replace("{alarm_id}", "alm_route_sweep_none")
        # Nor does any case, work order, approval, change or document the sweep names, so no
        # caller ever decides, completes or releases anything real.
        .replace("{approval_id}", "apr_routesweepnone000000")
        .replace("{work_order_id}", "wo_routesweepnone000000")
        .replace("{case_id}", "case-route-sweep-none")
        .replace("{snapshot_id}", "evs_routesweepnone000000")
        .replace("{result_id}", "imp-route-sweep-none")
        .replace("{document_id}", "RS-NONE")
        .replace("{revision}", "1")
        .replace("{change_id}", "00000000-0000-0000-0000-000000000000")
        # A real path out of the platform: every caller must be refused turning it on.
        .replace("{path}", "forecasts")
    )


def give_logo(admin_id: str) -> None:
    """The public logo route needs a logo to serve. tenant-check uploads one, but runs after this
    in the Phase 3 gate, so a new cluster has none yet. Only a missing logo is set."""
    with (
        port_forward(tenant_check.DEPLOYMENT, tenant_check.SYSTEM, 50051) as port,
        blocking_channel(port, tenant_check.HOST, client_bundle()) as channel,
    ):
        caller = tenant_check.Caller(channel, tenant_check.signing_key())
        found = caller.code("GetLogo", tenant_pb.GetLogoRequest(), None, TENANT)
        if found is grpc.StatusCode.NOT_FOUND:
            logo = tenant_pb.SetLogoRequest(image=PNG, content_type="image/png")
            caller.call("SetLogo", logo, admin_id, TENANT)
            print(f"Gave {TENANT} a logo, so its public logo route has one to serve", flush=True)


def call(method: str, path: str, token: str | None, member_id: str) -> httpx.Response:
    headers = {"Idempotency-Key": uuid.uuid4().hex}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    # A public route names the callers' own tenant, which has a logo to serve.
    tenant = TENANT if path.startswith("/api/v1/public/") else OTHER_TENANT
    url = BASE + fill(path, member_id, tenant)
    if path.endswith("/branding/logo") and method == "PUT":
        return httpx.put(url, content=PNG, headers={**headers, "Content-Type": "image/png"})
    body = BODIES.get((method, path))
    if body is not None:
        body = json.loads(fill(json.dumps(body), member_id))
    query = QUERIES.get((method, path))
    if path.endswith("/events"):
        # A stream: only its first answer matters.
        with httpx.stream(method, url, headers=headers, timeout=30) as streamed:
            if streamed.status_code != 200:
                streamed.read()
            return streamed
    return httpx.request(method, url, json=body, params=query, headers=headers, timeout=30)


def sweep(callers: list[Caller], member_id: str) -> int:
    failures = []
    for method, path in routes():
        kind = CLASSES.get((method, path))
        if kind is None:
            # Record mode: say what each caller is answered, to give the route its class.
            seen = []
            for caller in callers:
                answer = call(method, path, caller.token, member_id)
                got_code = None
                if answer.headers.get("content-type") == "application/problem+json":
                    got_code = answer.json().get("code")
                seen.append(f"{answer.status_code} {got_code}")
            print(f"record - {method} {path}: " + " | ".join(seen), flush=True)
            continue
        for caller in callers:
            status, code = caller.expected[kind]
            answer = call(method, path, caller.token, member_id)
            got_code = None
            if answer.headers.get("content-type") == "application/problem+json":
                got_code = answer.json().get("code")
            if answer.status_code != status or (code is not None and got_code != code):
                failures.append(
                    f"{method} {path} as {caller.name}: {answer.status_code} {got_code}, "
                    f"expected {status} {code}"
                )
    for failure in failures:
        print(f"not ok - {failure}", flush=True)
    return len(failures)


def main() -> int:
    unclassified = [route for route in routes() if route not in CLASSES]
    if unclassified and "--record" not in sys.argv:
        print(f"Give these routes a class in route_sweep.py: {unclassified}", file=sys.stderr)
        return 1
    admin_password = read_passwords(ADMIN_SECRET_FILE)["password"]
    password = strong_password()
    try:
        with keycloak_admin() as base:
            try:
                with admin_client(base, admin_password) as api:
                    admin_id = create_user(api, ADMIN_EMAIL, password)
                    ensure_member(api, ensure_tenant(api, TENANT, TENANTS[TENANT]), admin_id)
                    operator_id = str(
                        api.get(
                            f"/{REALM}/users", params={"email": demo_email(TENANT), "exact": "true"}
                        ).json()[0]["id"]
                    )
                    tenant_admin_id = tenant_check.user_id(api, demo_admin_email(TENANT))
                give_logo(tenant_admin_id)
                subprocess.run(
                    [
                        "kubectl", "--context", KUBE_CONTEXT, "--namespace=windops-system",
                        "exec", "deployment/windops-authorization", "--", "python", "-m",
                        "windops_authorization.bootstrap", "--tenant", TENANT,
                        "--user", admin_id, "--role", "tenant-administrator",
                    ],
                    capture_output=True, text=True, check=True,
                )  # fmt: skip
                with keycloak_public(through_gateway=False) as public:
                    realm = Realm(public)
                    admin = realm.login(ADMIN_EMAIL, password)
                    operator = realm.login(demo_email(TENANT), read_demo_passwords()[TENANT])
                if admin is None or operator is None:
                    raise RuntimeError("A sweep caller could not sign in")
                callers = [
                    Caller("no token", None, NO_TOKEN),
                    Caller("an operator", operator.access, OPERATOR),
                    Caller("a Tenant Administrator without a second factor", admin.access, ADMIN),
                ]
                with keycloak_public():
                    failed = sweep(callers, operator_id)
                    still = httpx.get(
                        f"{BASE}/api/v1/admin/users/{operator_id}",
                        headers={"Authorization": f"Bearer {admin.access}"},
                    ).json()
                count = len(routes()) * len(callers)
                check(failed == 0, f"All {count} calls to {len(routes())} routes failed safely")
                check(still.get("enabled") is True, "and none of the refused changes happened")
            finally:
                with admin_client(base, admin_password) as api:
                    delete_user(api, ADMIN_EMAIL)
    except (
        RuntimeError,
        OSError,
        httpx.HTTPError,
        subprocess.CalledProcessError,
        grpc.RpcError,
    ) as error:
        print(f"{type(error).__name__}: {error}", file=sys.stderr)
        return 1
    print("Route sweep passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
