# Phase 13 exit gate

**Result:** passed on 2 December 2026, on the local Minikube cluster, in 25 minutes, at no Claude cost.

SRS section 12 sets the gate: *all breaker tests pass, services scale independently, and capacity is documented.*

```bash
make images                # every service rebuilt with the phase's code
make phase-13-gate
```

Every image was rebuilt first, so every service ran the phase's code: round-robin channels, maximum connection
age, the in-flight limit, the egress switches and the measured sizes. Restarting every service at once on the new
images took 225 seconds, with one pod restarted (ADR 0051).

## What was proved

| Check | Result | Proves |
| --- | --- | --- |
| `capacity-record` | passed, 39 s | Every manifest sized from the measured record; the autoscalers, network policies and alert routes as generated |
| `chaos` | passed, 29 s | Every SRS 7.7 fault injected, breakers and bulkheads behaving as defined, with no gaps |
| `cluster-check` | passed, 339 s | Default-deny network policy refuses a client; a Cilium policy lets it in; removing it refuses again |
| `egress-check` | passed, 23 s | Each tenant's egress switches: who may turn one off, and what stops while it is off |
| `autoscaling-check` | passed, 93 s | Calls spread across three replicas, and an autoscaler adds one under load |
| `load-test SCENARIO=scaling` | passed, 334 s | Telemetry scaled alone, both replicas busy, and no other service moved |
| `load-test SCENARIO=gateway` | passed, 133 s | A device's limit let 600 through, a person's 120, opening investigations 10 |
| `alerts-check` | passed, 43 s | Every SRS 10.3 alert loaded and routed by owner and severity, end to end |
| `telemetry-check` | passed, 51 s | Ingestion through the gateway, on the rebuilt services |
| `bff-check` | passed, 8 s | A real sign-in through the gateway, and Web BFF's routes |
| `progress-check` | passed, 39 s | A rehearsed investigation through Web BFF, streamed, on the rebuilt services |

## The gate's three conditions

**All breaker tests pass.** `make chaos` runs every SRS 7.7 row against the real code: 30 dependencies, each fault
injected and its defined behavior checked, breakers and bulkheads among them (M13.1, M13.2, M13.2b).

**Services scale independently.**
- The autoscaling check spread 100 calls 34, 33 and 33 across three replicas (M13.4).
- The scaling scenario ran Telemetry at one replica, then two, and checked every other service's count held.
- At 2,080 samples a second, on a freshly restarted node:

| Telemetry replicas | Accepted a second | Batches accepted | p95 |
| --- | --- | --- | --- |
| 1 | 2,037 | 9,166 of 9,360 | 381 ms |
| 2 | 2,074 | 9,333 of 9,360 | 445 ms |

- On a fresh node, one replica nearly keeps up at this rate, so a second adds little. M13.5 measured the same load at
  604 and 1,379 a second on a node whose swap was full. The difference between the two runs is the node, not
  Telemetry. That is why the capacity record now names memory as this profile's limit.

**Capacity is documented.** [docs/capacity](../capacity/README.md) records each workload's measured CPU and memory,
the node's, the cost of a start, and what was chosen from them. [docs/load-tests](../load-tests/README.md) records
throughput and limits. `tests/test_capacity.py` fails if a manifest drifts from either.

## What the gate found

The first run, on a node that had run for six days, failed three checks. PostgreSQL's liveness probe, a
`pg_isready` inside the container, timed out under the load test's writes. The probe shares PostgreSQL's CPU limit.
Kubernetes killed the database, 15 times in 11 hours, and with it Keycloak's sign-in and a check's connection.
Then restarting the data tier, on a node whose swap was full, set off a storm that only a node restart cleared.

- **Data store probes:** liveness is now a TCP connection from outside, needing six failures in a row. Readiness
  allows 5 seconds and three failures. A busy store is slow, not dead, and a test keeps every data store so.
- **PostgreSQL's CPU limit** is 2000m: it is every service's one database.
- **The capacity record** now says memory, not CPU, limits the 10 GB profile. The 1 GiB of swap fills at steady
  state, so restart the data tier with the services paused, and size a fuller machine at 16 GB.
- **The load test** waits for the same calm as the gate, and each run in the gate keeps its own log.

The second run, on the restarted node, passed every check.

## Not proved here

- **Production capacity.** These are one laptop's figures. `make capacity` and `make load-test` measure any cluster
  again.
- **Azure.** The autoscalers, network policies and alert receivers wait for Phase 15 (ADR 0047, 0049, 0052).
