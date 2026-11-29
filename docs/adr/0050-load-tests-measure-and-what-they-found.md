# ADR 0050: Load tests that measure, and the four defects they found

**Status:** Accepted, 2026-11-29, for M13.5.

## Context

SRS 10.8 asks for load tests of telemetry, concurrent investigations, gateway limits and independent service
scaling. SRS 11.6 forbids claiming a performance target before a baseline is measured. The platform runs on one
6-CPU Minikube node (ADR 0001), so a test must not drive it into the restart storms seen in earlier gates.

## Decision

**`make load-test` measures and records; it asserts only what must hold whatever the figures.**
- Every batch answered as accepted is stored.
- Each SRS 7.5 limit lets no more through in a minute than it allows.
- One service scales while the others' replica counts stay as they were.
- Results go to `docs/load-tests/results/<scenario>.json`, and the summary to
  [docs/load-tests](../load-tests/README.md). M13.6 turns them into the capacity record.

**Telemetry load runs inside the cluster, as a second simulator.**
- It runs as a Job with the simulator's label, so it has the simulator's network policy: DNS and the gateway, and
  nothing else (ADR 0047).
- It uses the simulator's device credentials, so batches take the real path: gateway, device route, Telemetry
  Service. A port-forward never limits them.
- It stops a ramp when more than 5% of a step fails or its p95 passes 3 seconds, and every scenario waits for the
  node to settle first.

**Four defects found, and fixed.**

| Found | Cause | Fix |
| --- | --- | --- |
| Telemetry was killed for memory under a flood of device batches | Every request was taken in, each holding its batch until the database caught up | `windops_grpc.limits.InFlightLimit` on the HTTPS API: past `WINDOPS_HTTP_MAX_CONCURRENT_REQUESTS`, a request gets 503 with Retry-After at once. Telemetry sets 32. Health and metrics are never refused |
| After a large backlog, Telemetry was killed at every start, for good | The summarizer read every sample ingested since its last run into memory at once | It streams them from the database cursor, keeping only the periods they fall in |
| One device's jump in sequence numbers stopped every turbine's summaries | The jump overflowed the missing-sample count, and one failing period failed the whole run | A jump past an hour of samples is a restart, not a gap. Each period is summarized in a savepoint, so one that fails is logged and the rest go on |
| Opening investigations had no limit | The SRS 7.5 limit of 10 a minute per person was never built | Web BFF counts openings per person in its Redis window, and answers 429 with Retry-After |

## Consequences

- One Telemetry replica takes about 750 samples a second, 57 times the demo fleet. Two take 2.3 times one's
  throughput at the same load, and the other services stay at one replica.
- Past what it can take, Telemetry refuses, and devices send again. It no longer crashes, and a backlog no longer
  keeps it down.
- On one node, the next limit is the node itself, with PostgreSQL and Fault Detection busiest after Telemetry.
- The figures are this laptop's, not a claim about a production cluster. `make load-test` runs the same on any
  cluster the scripts can reach.
