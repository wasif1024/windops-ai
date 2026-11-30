# ADR 0051: Sizes from measurement, and starts that finish

**Status:** Accepted, 2026-11-30, for M13.6. Replaces ADR 0001's starting sizes; keeps its local profile.

## Context

Every manifest carried starting resources, "to be replaced with measured figures" (SRS 11). The local cluster also
fell into restart storms in Phases 10, 12 and 13: services crash-looped together, the node's load passed 100, and
only stopping services by hand and bringing them back in batches recovered it. M13.5's load tests and M13.6's
measurements found why.

A Python service costs about 3 CPU-seconds to start, and the Agent Runtime 7.6. At a 250m CPU limit, a service
alone takes 13 seconds, throttled for most of them. When many restart together, as after PostgreSQL restarts or at
a release, each runs slower still. They overran their 60-second startup window, were killed, and started again,
which kept the node saturated. A 1-second liveness timeout killed busy pods the same way, PostgreSQL among them.
And every rollout started each new pod beside its old one, so a release held two copies of every service on one
node.

## Decision

**Sizes come from measurement.**
- `make capacity` records each workload's steady CPU and memory, and its throttling, in `docs/capacity`.
- **CPU request:** the steady p95, rounded up to 10m, at least 10m.
- **Memory request:** the steady p95 plus 10%, rounded up to 16 Mi.
- **Memory limit:** at least 1.5 times the highest seen, steady or under load, and never lower than it was.
- **CPU limit for our Python services:** at least 1000m, and 1500m for the Agent Runtime, so a start takes seconds
  (ADR 0049's autoscalers follow the new limits).
- **CPU limit for platform workloads:** unchanged unless their use passed 70% of it.
- `tests/test_capacity.py` checks each manifest against `measured.json`. A memory limit at least 25% above the
  highest seen, a request covering the median, Python CPU limits, probe windows, and requests that fit the local
  profile.

**A start is given time to finish, and a busy pod is not taken for a dead one.**
- Every startup probe allows three minutes, and every liveness probe waits five seconds for an answer. The service
  template has both.

**Locally, a rollout replaces each pod in place.**
- The local overlay sets `maxSurge: 0, maxUnavailable: 1`, so a release never holds two of every service on one
  node. The production-style example keeps its surge, where each pod has room.

**The local profile stays 6 CPUs and 10 GB. The recommended full size becomes 8 CPUs and 16 GB,** in place of 24 GB:
nothing measured needs more.

## Consequences

- Restarting every service at once, the case that stormed before, now finishes in 151 seconds, with one pod
  restarted. Before, it never finished.
- PostgreSQL, which ran at 99% of its memory limit, has room; so do Tempo and the collector.
- A service that hangs at start is found in three minutes, not one.
- The figures are this laptop's. `make capacity` and `make load-test` measure any cluster again.
