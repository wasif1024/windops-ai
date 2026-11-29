# Load tests

SRS 10.8 asks for load tests of telemetry, concurrent investigations, gateway limits and independent service
scaling. SRS 11.6 asks that baselines be measured before any target is set. So these measure and record. They check
only what must hold whatever the figures: nothing accepted is lost, the limits hold, and one service scales while the
others stay as they are. M13.6 turns these figures into the capacity record.

```bash
make load-test                     # every scenario, about 25 minutes
make load-test SCENARIO=telemetry  # or scaling, gateway, investigations
```

Each run writes `results/<scenario>.json`, with the machine, the time and each figure. The figures below are from
29 November 2026, on one Minikube node of 6 CPUs and 10 GB, on a 16 GB Apple silicon laptop (ADR 0001). The node
also ran every other workload, the simulator's live fleet and the observability stack.

## Telemetry ingestion

Device batches of 10 samples go through the gateway's device route, as devices send them. They come from a Job inside
the cluster, beside the simulator, with its device credentials, so a port-forward never limits them. The demo fleet's
13 devices share the load, each staying below its own limit of 10 requests a second. Each step lasts 45 seconds.

| Asked, samples a second | Accepted a second | Batches accepted | p50 | p95 | p99 | Telemetry CPU |
| --- | --- | --- | --- | --- | --- | --- |
| 13 (the demo fleet) | 13.2 | 58 of 58 | 23 ms | 75 ms | 112 ms | 649m |
| 65 | 65.2 | 292 of 292 | 13 ms | 55 ms | 97 ms | 387m |
| 130 | 130.2 | 585 of 585 | 9 ms | 46 ms | 265 ms | 387m |
| 260 | 260.2 | 1,170 of 1,170 | 8 ms | 55 ms | 196 ms | 298m |
| 520 | 520.1 | 2,340 of 2,340 | 9 ms | 248 ms | 454 ms | 401m |
| 780 | 767.6 | 3,461 of 3,510 | 10 ms | 429 ms | 830 ms | 401m |
| 1,040 | 743.3 | 3,347 of 4,680 | 216 ms | 813 ms | 1,412 ms | 612m |

- One Telemetry replica takes about 750 samples a second, 57 times the demo fleet.
- Past that, it refuses what it cannot take at once, with 503 and Retry-After, and devices send it again. It never
  crashes. Every batch answered as accepted was stored.
- The CPU figure is the highest seen in each step, which includes the summarizer and the live fleet.

## Independent scaling

The same load, 2,080 samples a second in batches of 20, past what one replica takes, against one replica and then
two. Only the Telemetry Service's replicas change. The check fails if any other service's count moves.

| Telemetry replicas | Accepted a second | Batches accepted | Refused, to send again | p95 | Node load |
| --- | --- | --- | --- | --- | --- |
| 1 | 604 | 4,596 of 9,360 | 4,714 | 1,648 ms | 55 |
| 2 | 1,379 | 9,243 of 9,360 | 116 | 1,179 ms | 21 |

- **2.3 times the throughput.** The gateway spread the batches over both replicas, at 685m and 635m of CPU.
- **Telemetry scales on its own.** Every other service stayed at one replica.
- **The next limit is the node.** PostgreSQL reached 780m of CPU, and Fault Detection, reading every new sample,
  347m. A third replica on this one node would mostly compete with them.

## Concurrent investigations

Four investigations opened at once through Web BFF, as a person opens them, rehearsed so they cost nothing. They are
timed from opening to completion, with one Agent Runtime replica (two worker slots), then two.

| Runtime replicas | Case ID returned, p95 | First done | All four done |
| --- | --- | --- | --- |
| 1 | 1.9 s | 48 s | 54 s |
| 2 | 0.9 s | 38 s | 52 s |

- Each investigation is opened at once, with its case ID returned in under two seconds (API-003).
- At this size, the time goes to freezing each case's evidence, which the evidence builder does on a schedule,
  not to waiting for a worker. A second runtime replica saves little until more runs wait than there are slots.
  Live runs on Claude take minutes, which this rehearsal does not show.

## Gateway limits

Each limit from SRS 7.5, sent a concurrent burst at the top of a minute, as the limiters count in fixed one-minute
windows.

| Limit | Sent | Let through in the minute | Refused | Refusal p95 |
| --- | --- | --- | --- | --- |
| A device, 600 a minute | 700 | 599 | 101 | 69 ms |
| A person, 120 a minute | 150 | 120 | 30 | 209 ms |
| Opening investigations, 10 a minute | 14 | 10 | 4 | 9 ms |

- The device's 600th slot went to the simulator, which sends for the same device.
- The investigation limit did not exist before this module. The test found it missing (ADR 0050).
- The anonymous sign-in limit, 5 a minute per address, is proven by `make gateway-policy-check`.

## What the load tests found

Four defects, each fixed, with a test, in ADR 0050:

1. Under a flood of device batches, the Telemetry Service took every request in, and was killed for memory. It
   now has a limit on requests in flight.
2. After a large backlog, its summarizer read every new sample into memory at once. It was killed at every start,
   so it never recovered. It now streams them.
3. A device whose sample count jumped far ahead overflowed the count of missing samples. One failing period then
   stopped every turbine's summaries. A jump past an hour is now a restart, and each period is summarized on its
   own.
4. The SRS limit on opening investigations was never built. Web BFF now applies it.
