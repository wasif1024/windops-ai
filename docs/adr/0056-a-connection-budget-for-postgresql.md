# ADR 0056: A connection budget for PostgreSQL, each login held to its share

**Status:** Accepted, 2026-12-02, for M14.3b.

## Context

Each service's pool allowed 5 connections and 5 more under load, Telemetry's 15, and Keycloak's 100 by default.
Together they could ask the one PostgreSQL server (ADR 0003) for over 300 connections. It allowed 100.

Day to day they used about 80, as each pool keeps its connections. But M14.3's verification slowed the disk for
minutes. Queries waited, pools opened more, and all 100 were taken. Even the administrator was turned away. Any
stall would have done the same: a slow disk, a long lock, a load test. Every service would then fail at once,
not only the slow ones.

## Decision

**Each pool's size is a setting, never code.**
- `WINDOPS_DATABASE_POOL_SIZE` and `WINDOPS_DATABASE_MAX_OVERFLOW` default to 3 and 2, in `.env.example`.
  `create_service_engine` reads them.
- A service that needs more sets both in its own Deployment:
  - Telemetry, the busiest writer, 10 and 5, as before;
  - the Agent Runtime 5, a connection per worker slot and three for its API. It will not start with fewer
    than its slots need.
  - the PostgreSQL MCP 2, with no overflow, as before.
- A test fails if a service sizes its pool in code.

**Keycloak's pool is capped at 10,** from its default of 100.

**Each login is limited to its share.**
- A share is the pool's size plus overflow, for each replica the local overlay runs, plus one for the migration
  Job, which signs in as the service.
- `make postgres-provision` sets each login's `CONNECTION LIMIT` to its share. A service that runs away is
  refused itself, and leaves every other service its connections.

**The shares fit the server, and a test keeps them so.**
- `make connection-budget` adds the shares to the administrator's allowance (6: backups, provisioning,
  checks) and the 3 slots PostgreSQL keeps for superusers.
- The total is 153. `max_connections` rises from 100 to 160.
- PostgreSQL's memory limit rises from 768 MiB to 1 GiB. Each connection costs about 2 MiB, measured; a test
  keeps half as much again to spare.
- Provisioning refuses a budget that does not fit.

**`make connections-check` proves it on the cluster:**
- the server runs with the limit;
- each login's limit is its share;
- one login at its share is refused while the administrator still connects;
- every login is within its share now.

## Consequences

- Most services can now hold 5 connections at once, where they could hold 10. Their pools are also their
  PostgreSQL bulkheads (ADR 0045). A service that needs more is given it by its Deployment and the budget, not
  by a default every service shares.
- A burst beyond a service's share waits in its own pool, then fails for that service alone.
- Adding a service, or a replica, adds its share. The test fails until the budget fits, by a smaller pool or a
  larger `max_connections`.
- In Azure, the managed server's `max_connections` follows its size, and its built-in PgBouncer can pool across
  services. Phase 15 sets the budget against that server.
