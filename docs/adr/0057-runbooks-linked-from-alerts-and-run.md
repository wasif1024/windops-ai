# ADR 0057: Runbooks linked from every alert, and their checks run

**Status:** Accepted, 2026-12-03, for M14.4.

## Context

M13.7 gave every alert an owner and a severity, and routed it. It did not say what the owner should do. Procedures
lived in ADRs, in check scripts and in people's memory: how to recover from a restart storm, rotate a password, or
roll back a release.

Runbooks go stale quietly. A command is renamed, a metric's label changes, an alert is added without one. The
first time anyone finds out is during an incident.

Writing them found three problems on the cluster:
- the gateway had been gone since M14.2: `make gateway-check` deleted it when it finished, and every turbine went
  silent;
- a night's backup was missed during a restart storm, and nothing alerted, as kube-state-metrics did not collect
  CronJobs;
- a command that looked right, `kubectl get` by name across namespaces, does not work.

## Decision

**One runbook per alert, by owner, in `docs/runbooks/`.**
- Each says what the alert means, then **Check**, **Fix** and **Confirm**.
- Every alert's `runbook_url` annotation links its section, so a page leads straight to it.
- Operating and recovery procedures sit beside them.

**Check commands only read, and they run.**
- A Check command must be a read-only `make` target or `kubectl` only reading, with bounded logs. A test refuses
  anything else, including a command chained after one that reads.
- `make firing` lists what is firing, with each runbook's link. `make metric QUERY=...` asks Prometheus anything, from
  inside its pod, so nothing is forwarded.
- `make runbooks-check` runs every Check command on the cluster, and proves each loaded alert links its runbook.

**The runbooks are tested against the rules.**
- `tests/test_runbooks.py` fails if an alert has no runbook, or the wrong link. It also fails if a runbook's severity
  differs from its rule, or a runbook names a `make` target or a link that does not exist.

**Procedures are rehearsed, and say so.**
- A rollback, a password rotation, a missed backup's re-run and a pause and resume of the workloads were each done on
  the cluster.
- The image signing key's rotation is marked not yet rehearsed.

**What the problems needed.**
- `make gateway-check` no longer deletes the gateway.
- kube-state-metrics collects CronJobs. `WindopsBackupMissed` warns when no scheduled backup has succeeded for 26
  hours.
- `make pause-workloads` and `make resume-workloads` script the restart-storm recovery done by hand four times.

## Consequences

- Adding an alert needs its runbook in the same change, or the tests fail.
- A runbook's commands are only proven to run, not to find the problem. Fix steps are reviewed, and rehearsed where
  marked.
- The runbook links point to `main` on GitHub. A runbook changed on a branch is linked once merged.
- On Azure, alerts carry the same annotations into Azure Monitor's action groups (M15). Check commands are written
  for the local context, `windops`; on Azure, `make azure-logs` reads the cluster's logs.
