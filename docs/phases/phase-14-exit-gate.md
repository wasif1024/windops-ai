# Phase 14 exit gate

**Result:** passed on 2026-12-03, in 8 minutes, on a local Minikube cluster built from nothing by the SRS 11.4
bootstrap, at no Claude cost. The independent penetration test, M14.1b, waits on an outside tester. It is recorded as
open, finding F-11, not as passed.

SRS section 12 sets the gate: *no critical findings remain, and a clean `make` bootstrap passes the smoke and
end-to-end tests.*

```bash
make cluster-delete                 # destroys the cluster and all its data: the gate never runs this itself
make cluster images secrets infra identity-seed migrate services seed-demo smoke-test
make phase-14-gate
```

## The clean bootstrap

From no cluster, on a 16 GB laptop at the local profile (6 CPUs, 10 GB):

| Step | Time |
| --- | --- |
| `make cluster-delete` | 37 s |
| `make cluster` | 4 min 26 s, most of it Cilium starting on the new node |
| `make images` | 15 min 27 s, every image built, pushed and signed |
| `make secrets` | 7 s |
| `make infra` | 10 min 36 s, every third-party image pulled for the first time |
| `make identity-seed` | 39 s |
| `make migrate` | 2 min 9 s |
| `make services` | 11 s, then the wait for every workload and the gateway's routes |
| `make seed-demo` | 2 min 40 s |
| `make smoke-test` | 6 s: 46 workloads ready, both demo tenants signed in, their cases waiting for review |

It took two clean runs. The first found three gaps that only a cluster built from nothing has, and the second found two
more in the first fix. Every step up to `make migrate` passed unaided on the second run. `make services` was rerun on
that same cluster once its two fixes were in, and passed with the rest:

- **`make cluster`** applied the registry while the new node was still NotReady: Cilium takes minutes to start, and
  the registry's 3-minute wait ran out. It now waits up to 10 minutes for the node first.
- **`make infra`** waited 3 minutes for PostgreSQL, NATS and the PKI, too short while every image is pulled for the
  first time. They wait 10 minutes now.
- **`make services`** never loaded the gateway's routes and certificates, which live in its own etcd. SRS 11.4 does
  not list `make gateway-routes`, and the old cluster had kept them for weeks. On a new cluster the gateway refused
  every TLS connection, and `make seed-demo` failed. `make services` loads them now.
- **Its wait** first used `condition=Available`, which a new one-replica Deployment has at once, so it waited for
  nothing. It now waits for each Deployment's rollout.
- **The simulator** becomes ready only once its turbines have device credentials, which `make seed-demo` gives. So
  `make services` does not wait for it, and the smoke test checks it after seeding.

## What was proved

| Check | Result | Proves |
| --- | --- | --- |
| `findings` | passed, 1 s | No critical finding unresolved, the register's tally true; the governance pack, acceptance and runbook records complete |
| `smoke-test` | passed, 3 s | Health, a real login, gRPC through Web BFF, the demo cases and their tenancy, live data, no critical alert |
| `full-flow-check` | passed, 331 s | A fault to its verification, end to end, with 0 approval bypasses |
| `signing-check` | passed, 11 s | Only signed images run; unsigned, wrongly signed, replaced and outside images are refused |
| `backup-check` | passed, 65 s | Every backup item restores identically, and damage is refused |
| `connections-check` | passed, 9 s | Each PostgreSQL login held to its share of the connection budget |
| `runbooks-check` | passed, 11 s | Every alert's runbook, and the checks in each, on the cluster |
| `pentest` | passed, 3 s | The edge and the services attacked as an outsider and an operator |

## Findings

The [register](../security/findings.md) holds 12 findings: none critical, one high (resolved), three medium and seven
low, each resolved or accepted, and one open: the independent penetration test. M14.7 added F-12, a tenant-isolation
gap its route sweep found and fixed. `tests/test_findings.py` now keeps the register's tally true. It found the Low
count had been wrong since M14.1: two were accepted, not one.

## What remains

- **M14.1b**, the independent penetration test, by an outside tester.
- **The paid Claude run** of the [final acceptance](final-acceptance.md#the-paid-run): critical safety escalation,
  benchmark task success, and criterion 4 on Claude, once funds are added and the project owner approves the estimate.
- **Phase 15**, the Azure deployment.
