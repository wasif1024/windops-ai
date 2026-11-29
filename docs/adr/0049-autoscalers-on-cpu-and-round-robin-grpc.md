# ADR 0049: Autoscalers on CPU, and gRPC calls spread across replicas

**Status:** Accepted, 2026-11-29, for M13.4.

## Context

K8S-003 asks for Horizontal Pod Autoscalers, from metrics-server, for the stateless services, the Agent Runtime's
workers and telemetry ingestion. K8S-004 asks that gRPC calls spread across a service's replicas. K8S-007 keeps the
local overlay at one replica each, with autoscaling off unless a test turns it on.

Every gRPC Service was already headless, so its name resolves to each ready pod. But every channel used gRPC's
default policy, `pick_first`, which sends every call to the first address. A second replica took no calls from a
caller already connected, and an autoscaler adding one would have changed nothing.

## Decision

**Every channel uses round robin.**
- `windops_grpc.tls.CHANNEL_OPTIONS` sets a service config with `round_robin`. A channel connects to every pod the
  name resolves to, and takes turns.
- A caller finds new replicas when it resolves the name again. So every server closes each connection after five
  minutes. A call under way then has 330 seconds to finish, longer than the longest call: an investigation's
  300-second watch.
- The HTTP Services stay as they are: the gateway, the frontend and the MCP servers. kube-proxy already spreads
  their connections.

**Each stateless workload has an autoscaler, in the production-style example.**
- `make autoscaling` generates `infrastructure/kubernetes/base/autoscaling` from the services' manifests. A test
  fails until a new service has an autoscaler, or a reason it never scales. Three never do:
  - the simulator, as a second copy would send every sample twice;
  - the two demonstration services.
- **CPU, as an absolute figure:** each scales out when its pods average more than 60% of their CPU limit.
  - Requests are set low for a 16 GB laptop (ADR 0001), from 10 to 50 millicores. A percentage of the request would
    scale a service that is only idling.
  - M13.6 measures real figures, and these follow them.
- **Two to six replicas:** more for those that take more of the load. Telemetry, which takes every device sample,
  goes up to ten; the gateway, Web BFF and the Agent Runtime up to eight.
- **Scale-down:** one pod a minute, after five quiet minutes, so a burst of investigations keeps its workers between
  runs. A worker removed mid-run hands its run back, and another replica carries it on (ARC-007).
- **Replica count:** the example overlay no longer sets one, as the autoscalers own it. A set count would reset it
  at every apply.
- **Agent Runtime:** it scales on CPU too, as SRS K8S-003 names metrics-server. Queue depth would track its load
  better, but needs a custom metrics adapter. That is left for when a measured run shows CPU lags the queue.

**Locally, a check turns autoscaling on (K8S-007).**
- `make autoscaling-check` uses the two demonstration services: the gateway calls the sample caller, which calls the
  sample responder over signed gRPC with mutual TLS.
- **Spread:** with three responder replicas, a hundred calls split 34, 33 and 33.
- **Autoscaling:** an autoscaler on the responder, reading 133 millicores from metrics-server, added a replica under
  load.
- It then puts everything back to one replica, with no autoscaler.

**Not on Azure yet.** The Azure stage decides AKS node sizes and costs before any workload runs two replicas there.

## Consequences

- A second replica of any service takes its share of calls once its callers reconnect, within five minutes, and at
  once for a new caller.
- The next full deployment rebuilds every image with the new channel and server options. Until then, services
  deployed earlier keep `pick_first`, which is how they ran with one replica each.
