# Security alerts

Runbooks for the alerts the **security** owner receives: sign-ins, refusals, and administrators' own actions. See
[how to use the runbooks](README.md), and the [security design](../security.md) and
[roles and permissions](../rbac.md) they rely on.

The commands under **Check** only read, and `make runbooks-check` runs every one of them on the cluster. The
**Security** dashboard in Grafana shows the same figures over time (`make observability-forward`).

## WindopsManyFailedSignIns

**Warning.** More than 20 sign-ins failed in 10 minutes.

**Check**

```sh
make metric QUERY='sum by (error) (increase(keycloak_user_events_total{realm="windops",event="login",error!=""}[1h]))'
```

**Fix**

- Keycloak already slows the attempts: after 5 failures an account waits a minute, then longer, up to 15 minutes. It
  never locks an account for good, so an attacker cannot lock people out.
- `user_not_found` across many names from one place is someone guessing accounts. `invalid_user_credentials` for one
  user is usually that person, who has forgotten a password.
- The realm does not store sign-in events, so the counts by error above are what there is. Many attempts from one
  address are held back by the gateway's per-address limits ([WindopsSustainedRateLimiting](#windopssustainedratelimiting)).
- An account that is being attacked can have its sessions ended from the administrator console.

**Confirm:** the failures stop rising, and the alert clears 10 minutes later.

## WindopsManyAccessDenials

**Warning.** More than 20 calls were refused for permission in 10 minutes. Each refusal is in the audit trail, with
who asked for what.

**Check**

```sh
make metric QUERY='sum(increase(windops_audit_records_total{action="authorization.denied"}[1h]))'
```

**Fix**

- The administrator console's audit view lists each refusal: the user, the permission and the resource.
- Many refusals for one user, across many resources, is someone probing. End their sessions and remove their roles
  from the administrator console, then find out why.
- Many users refused the same permission just after a release, or a change to roles, is a defect or a wrong grant.
  Fix the grant, or [roll back the release](operations.md#roll-back-a-release).

**Confirm:** the refusals stop rising.

## WindopsSustainedRateLimiting

**Warning.** The gateway refused more than 100 requests for their rate in 10 minutes.

**Check**

```sh
make metric QUERY='sum by (route) (increase(apisix_http_status{code="429"}[1h]))'
```

**Fix**

- The gateway limits each address, so a refused caller is slowed and nobody else is. `make gateway-policy-check`
  proves the limits.
- One client of the API sending too fast needs to slow down; its owner is told.
- Many addresses at once, on the sign-in or device routes, is an attack. The limits hold it back; a larger one is
  stopped at the network's edge, in front of the gateway, as Azure does with its own protection.

**Confirm:** the refusals stop rising.

## WindopsBreakGlassStarted

**Info.** A Platform Administrator started break-glass access to a tenant's data
([RBAC-003](../rbac.md#break-glass-rbac-003)). It is read-only, recorded with its reason, and ends by itself.

**Check**

```sh
make metric QUERY='sum(increase(windops_audit_records_total{action=~"authorization.break_glass.*"}[1d])) by (action)'
```

**Fix**

- Read its reason in the Platform console's break-glass list, or the tenant's audit trail, where the tenant sees it
  too.
- Confirm with the administrator who started it, and with the tenant, that it was expected.
- If it was not, end it at once from the Platform console, end the administrator's sessions, and treat it as a
  security incident: every use of it is in the audit trail as `authorization.break_glass.used`.

**Confirm:** it is ended, by itself or by hand, and its reason is known.

## WindopsAdministratorRoleGranted

**Info.** Someone was granted the Tenant Administrator or Platform Administrator role.

**Check**

```sh
make metric QUERY='sum by (action) (increase(windops_audit_records_total{action=~"authorization.role.granted.*"}[1d]))'
```

**Fix**

- The administrator console lists who granted it, to whom, and when.
- Confirm with the person who granted it that it was intended.
- If it was not, revoke it from the administrator console. A revoked grant is ended, not deleted, so the record of it
  stays. Then find out how it was granted, as an administrator's account may be compromised.

**Confirm:** every administrator grant of the day is known.
