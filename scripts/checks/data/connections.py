#!/usr/bin/env python3
"""Prove every PostgreSQL login is held to its share of connections (ADR 0056).

On the cluster:

- the shares fit within PostgreSQL's `max_connections`, which the server runs with;
- every login's connection limit is its share, as `make postgres-provision` sets it;
- a login asking for more than its share is refused, and only it: the administrator, and every
  service, still connect;
- the connections in use now fit within the budget.

The login it fills is the PostgreSQL MCP's, whose share is the smallest, so no service people use
is held up. Its sessions sleep for seconds and end by themselves.
"""

import sys

from scripts.checks.data.postgres import admin_sql, required
from scripts.setup.connection_budget import budget
from scripts.setup.provision_postgres import (
    DIAGNOSTICS,
    NAMESPACE,
    POD,
    database_name,
    read_passwords,
)

LOGIN = database_name(DIAGNOSTICS)
REFUSED = "too many connections for role"
failures: list[str] = []


def check(condition: bool, message: str, detail: str = "") -> None:
    if not condition:
        failures.append(message)
        print(f"not ok - {message}\n  {detail.strip()[:400]}", flush=True)
        return
    print(f"ok - {message}", flush=True)


def fill(login: str, password: str, sessions: int) -> list[str]:
    """Open this many sessions as the login at once, each sleeping a while. Return each outcome."""
    connect = f"host=127.0.0.1 sslmode=require user={login} dbname={login} connect_timeout=5"
    sleep = "--no-psqlrc --tuples-only --no-align --command='SELECT pg_sleep(8), 1'"
    admin = "--username=windops_admin --dbname=postgres --no-psqlrc --tuples-only --no-align"
    # The password arrives on stdin, never in a process listing.
    script = (
        "read -r PGPASSWORD; export PGPASSWORD; "
        f"for i in $(seq 1 {sessions}); do "
        f'(psql "{connect}" {sleep} > /tmp/session.$i 2>&1; '
        'echo "exit $?" >> /tmp/session.$i) & '
        "done; sleep 3; "
        f"PGPASSWORD= psql {admin} --command='SELECT 1' > /tmp/admin 2>&1; wait; "
        f'for i in $(seq 1 {sessions}); do echo "--- session"; cat /tmp/session.$i; done; '
        "echo '--- admin'; cat /tmp/admin; rm -f /tmp/session.* /tmp/admin"
    )
    output = required(
        "exec", "--stdin", POD, f"--namespace={NAMESPACE}", "--", "sh", "-c", script,
        stdin=f"{password}\n",
    )  # fmt: skip
    return output.split("--- ")[1:]


def main() -> int:
    shares, needed, allowed = budget()
    check(needed <= allowed, f"the shares and allowances need {needed} of {allowed} connections")
    running = int(admin_sql("postgres", "SHOW max_connections"))
    check(running == allowed, f"PostgreSQL runs with max_connections {allowed}", str(running))

    limits = dict(
        line.split("|")
        for line in admin_sql(
            "postgres",
            "SELECT rolname, rolconnlimit FROM pg_roles WHERE rolname LIKE 'windops\\_%'",
        ).splitlines()
    )
    wrong = {
        login: (limits.get(login), share)
        for login, share in shares.items()
        if limits.get(login) != str(share)
    }
    check(not wrong, f"each of {len(shares)} logins is limited to its share", str(wrong))

    password = read_passwords()[DIAGNOSTICS]
    outcomes = fill(LOGIN, password, shares[LOGIN] + 2)
    sessions = [o for o in outcomes if o.startswith("session")]
    admin = next(o for o in outcomes if o.startswith("admin"))
    refused = [s for s in sessions if REFUSED in s]
    served = [s for s in sessions if s.rstrip().endswith("exit 0")]
    check(
        bool(refused),
        f"{LOGIN} is refused beyond its share of {shares[LOGIN]}",
        "\n".join(sessions),
    )
    check(len(served) <= shares[LOGIN], "and never holds more than its share", "\n".join(sessions))
    check("1" in admin.split(), "the administrator still connects while it is full", admin)

    in_use = admin_sql(
        "postgres",
        "SELECT usename, count(*) FROM pg_stat_activity "
        "WHERE usename LIKE 'windops\\_%' GROUP BY 1",
    )
    over = {
        login: int(count)
        for login, count in (line.split("|") for line in in_use.splitlines())
        if login in shares and int(count) > shares[login]
    }
    check(not over, "every login's connections now are within its share", str(over))
    total = sum(int(line.split("|")[1]) for line in in_use.splitlines())
    print(f"In use now: {total} of {allowed}, across {len(in_use.splitlines())} logins")

    if failures:
        print(f"{len(failures)} failed", file=sys.stderr)
        return 1
    print("Every login is held to its share, and the shares fit")
    return 0


if __name__ == "__main__":
    sys.exit(main())
