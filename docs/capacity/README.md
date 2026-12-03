# Capacity record

SRS 11 and 11.6 ask for measured figures in place of the starting Minikube sizes. These come from two measurements
on 30 November 2026, on one Minikube node of 6 CPUs and 10 GB, on a 16 GB Apple silicon laptop (ADR 0001):

- **Steady state:** `make capacity`, 10 minutes of the live demo fleet with every workload running, recorded in
  [measured.json](measured.json).
- **Under load:** `make load-test`, the M13.5 load tests, recorded in [docs/load-tests](../load-tests/README.md).

[ADR 0051](../adr/0051-sizes-from-measurement-and-starts-that-finish.md) records how each figure was chosen, and
`tests/test_capacity.py` fails if a manifest drifts from it.

## The node

| | CPU | Memory, working set |
| --- | --- | --- |
| Steady state, median | 1.34 CPUs | 8.1 GiB |
| Steady state, highest | 1.90 CPUs | 8.1 GiB |
| Load tests, highest | 5.3 CPUs | 8.5 GiB |
| Every workload's requests | 1.47 CPUs | 6.6 GiB |
| Every workload's limits | 39.8 CPUs | 13.4 GiB |

- **The local profile stays at 6 CPUs and 10 GB, but memory is its limit, not CPU.** Every workload runs, with its
  requests at a quarter of the CPU and two thirds of the memory. But the working set is about 8 GiB of the node's
  11, with page cache besides, and the 1 GiB of swap fills at steady state, even just after the node restarts.
  Once it is full, anything that adds memory at once, such as restarting the data stores while every service
  reconnects, makes the node swap until it stalls. The Phase 13 gate found this (M13.8). Run one long check at a
  time, and restart the data tier with the services paused.
- **The recommended full size is 8 CPUs and 16 GB,** in place of 24 GB. The extra memory is the part that matters:
  it holds the working set without swapping, with room for image builds and the load tests beside the platform.
- **Limits add up to more than the node,** as they should. A limit caps one workload's burst, such as its start;
  only requests are reserved.

## Starting every service at once

A release, or a recovery, restarts every service together. Each start costs CPU, measured alone on a calm node:

| Service | CPU-seconds to start | Seconds to ready, at a 250m limit | Throttled |
| --- | --- | --- | --- |
| Asset, Alarm, Knowledge (typical) | 2.6 to 2.8 | 13 | 80 to 90% of the time |
| WindOps MCP | 2.4 | 11 | 94% |
| Agent Runtime | 7.6 | 17, at 500m | 70% |
| Telemetry | 3.4 | 7, at 1000m | never |

With CPU limits of 250m and a 60-second startup window, services restarted together on a crowded node overran
their window, were killed and started again, and the node never recovered without help. It happened in Phases 10,
12 and 13. Restarting every service at once, on this node, measured:

| Settings | Until every service was ready | Peak node load | Pods killed and restarted |
| --- | --- | --- | --- |
| Before M13.6 | Never, without stopping services by hand | 65 to 240 | About 50 each |
| Measured sizes, CPU limits of 1000m, three-minute startup windows | 596 s | 173 | 39 |
| And each pod replaced in place, locally | 151 s | 56 | 1 |

## Each workload

Steady state, highest seen in 10 minutes, then what the manifests now set. Memory limits also cover the highest seen
under load.

| Workload | CPU | Memory | CPU request / limit | Memory request / limit |
| --- | --- | --- | --- | --- |
| PostgreSQL | 184m | 506 Mi | 190m / 2000m | 560 Mi / 1 Gi |
| Telemetry | 106m | 106 Mi, 185 Mi under load | 110m / 1000m | 128 Mi / 512 Mi |
| Fault Detection | 103m | 112 Mi, 141 Mi under load | 110m / 1000m | 128 Mi / 448 Mi |
| Keycloak | 16m | 545 Mi | 20m / 1000m | 608 Mi / 1 Gi |
| Tempo | 54m | 429 Mi | 60m / 250m | 480 Mi / 704 Mi |
| Grafana | 28m | 417 Mi | 30m / 500m | 464 Mi / 640 Mi |
| Prometheus | 39m | 243 Mi | 40m / 500m | 272 Mi / 384 Mi |
| Loki | 17m | 194 Mi | 20m / 500m | 224 Mi / 320 Mi |
| Agent Runtime | 26m | 174 Mi | 30m / 1500m | 192 Mi / 640 Mi |
| Postgres MCP (development) | 70m | 147 Mi | 70m / 1000m | 176 Mi / 256 Mi |
| Qdrant | 4m | 122 Mi | 10m / 1000m | 144 Mi / 384 Mi |
| OpenTelemetry Collector | 13m | 112 Mi | 20m / 250m | 128 Mi / 192 Mi |
| Other MCP servers | 11m to 57m | 98 to 119 Mi | 20m to 60m / 1000m | 112 to 144 Mi / 256 Mi |
| Other domain services | 13m to 32m | 89 to 101 Mi | 20m to 40m / 1000m | 112 Mi / 192 to 384 Mi |
| NATS | 17m | 76 Mi | 20m / 1000m | 96 Mi / 256 Mi |
| Web BFF | 11m | 66 Mi | 20m / 1000m | 80 Mi / 192 Mi |
| Gateway | 14m | 63 Mi | 20m / 1000m | 80 Mi / 256 Mi |
| Others | under 10m | under 50 Mi | 10m to 20m | 16 to 64 Mi |

Three were close to their memory limits before: PostgreSQL at 99%, which a burst would have killed, and taken
every service's connections with it; Tempo at 84%; and the collector at 88%.

PostgreSQL's limits have risen since: 2000m of CPU at the Phase 13 gate (ADR 0051), and 1 Gi of memory
for up to 160 connections in M14.3b (ADR 0056).

## Measuring again

```bash
make capacity MINUTES=30   # steady state, into measured.json
make load-test             # under load, into docs/load-tests/results
```

Then change the manifests, and `tests/test_capacity.py` checks them against the new figures.
