# ADR 0064: One rule on each Service Bus subscription, checked after every deploy

**Status:** Accepted, 2026-12-07, for Phase 15 step 5.

## Context

The third run of the Demo stage replayed a recorded fault through the gateway, and no case followed in 15 minutes.
Telemetry stored the replay and published about 2,300 `telemetry.received` events to the `windops-telemetry` topic.
Service Bus's metrics showed none leaving it, and nothing waited in, or was dead-lettered from, the
`fault-detection` subscription. The subscription had no rule. Service Bus drops a message that no subscription's
rules accept, so the detector never heard of the turbine, and nothing reported an error.

Nine of the fifteen subscriptions had no rule, among them `investigation` (`fault.detected`) and `audit`. The other
six had theirs. The Bicep wrote each subscription's filter over the `$Default` rule that Service Bus makes with a
subscription, and every one of those writes had succeeded, at 17:23 and again at 18:33, minutes before the rules
were found missing. Nothing in the repository deletes a rule from an existing subscription.

Why Service Bus kept some writes and not others is not known. What is known: writing over `$Default` did not
reliably leave a rule, a deploy that loses one reports success, and nothing caught it.

## Decision

**The Bicep writes a rule of its own, `subjects`,** as `make servicebus-provision` already does locally, and never
writes `$Default`.

**After each deploy, `scripts/setup/azure_servicebus.py` puts every subscription right and reads it back.** For each
subscription, it creates `subjects` with the filter `windops_events.servicebus` sets wherever it is missing or
differs. Only then does it remove every other rule, `$Default` among them, so a subscription is never left with no
rule. It then reads every subscription's rules again, and the deploy fails unless each has exactly `subjects` with
its own filter. It uses Azure Resource Manager, as the Bicep does, so the Service Bus firewall does not apply.

**Prove checks the same,** and names each subscription that is wrong.

The demo seed's detector hold also marks the turbine as seen now. A row left by an earlier, failed seed was otherwise
too old for the detector to count the turbine as streaming.

## Consequences

- A subscription that would drop its events fails the Deploy stage, instead of a stage much later timing out.
- The deploy takes a little longer: a few Resource Manager calls for each of the fifteen subscriptions.
- While the deploy puts a subscription right, it may for a moment hold both `subjects` and `$Default`, and so
  receive every subject on its topic. A consumer dead-letters an event it does not expect. Compute is being
  deployed at that moment, so no consumer is running yet.
- A new consumer needs nothing more: its subscription in `SUBSCRIPTIONS` is all both checks read.
