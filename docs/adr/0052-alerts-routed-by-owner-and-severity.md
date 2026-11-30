# ADR 0052: Alerts routed by owner and severity

**Status:** Accepted, 2026-11-30, for M13.7.

## Context

SRS 10.3 lists ten kinds of alert, and asks that they route by severity and owner. There were 25 rules, built module
by module. None covered sustained errors or latency, and weather freshness had no metric at all: its Data Freshness
panel still said it "arrives in M6.3". No rule had an owner, and Alertmanager sent every alert to one receiver that
did nothing.

## Decision

**Every SRS 10.3 category has alerts, and a test keeps it so.**
- **New: sustained errors.** `WindopsServiceErrors` fires when server faults pass 5% of a service's calls for
  10 minutes, given real traffic. Server faults are UNAVAILABLE, INTERNAL, UNKNOWN, DEADLINE_EXCEEDED and DATA_LOSS,
  never a refusal of the caller's own request.
- **New: sustained latency.** `WindopsServiceSlow` fires when a unary call's p95 passes 5 seconds for 10 minutes.
  Streams and Sandbox tasks are left out, as they last as long as they must. A batch turbine evaluation's steady 4
  seconds sits below the threshold.
- **New: failed ingestion.** `WindopsRequestsShed` fires when a service refuses at its in-flight limit for 10 minutes
  (ADR 0050).
- **New: stale data.** `WindopsWeatherStale` fires when most forecasts are stale or unavailable for 15 minutes. It
  reads a new counter of the Weather Service's answers by freshness, which the Data Freshness dashboard now also
  shows.
- **Changed:** `WindopsTargetDown` is critical. A service that cannot be reached for five minutes is an outage.

**Each rule has one of five owners, and a severity.**
- The owners are platform, fleet, agents, security and evaluation. `docs/observability.md` lists what each owns.
- **Critical** goes to `<owner>-page`, after 10 seconds and then every hour.
- **Warning** goes to `<owner>`, every 4 hours.
- **Info** goes to `<owner>-record`, daily.
- A critical alert holds back its owner's warnings in the same namespace: one outage, one page.
- An alert with no owner goes to platform, so none is lost.

**Locally, the receivers send nothing off the laptop.**
- Alertmanager records which receiver each alert reached. That is what `make alerts-check` checks, end to end.
- The Azure Monitor rules carry the same owner and severity labels. In M15, each receiver becomes an action group
  with its people.

## Consequences

- Every alert says who owns it and how urgent it is, and reaches that owner's receiver.
- A new rule without an owner and a severity fails a test.
- Who is paged, and how, is decided with the Azure deployment, where the people and channels are real.
