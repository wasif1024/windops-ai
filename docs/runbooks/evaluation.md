# Evaluation alerts

Runbooks for the alerts the **evaluation** owner receives: the daily live suite (EVL-001), which asks the real
Tavily and weather providers through the platform. See [how to use the runbooks](README.md) and the
[evaluation strategy](../evaluation-strategy.md).

The commands under **Check** only read, and `make runbooks-check` runs every one of them on the cluster.

## WindopsLiveSuiteFailing

**Warning.** The live suite's latest run failed. A provider is down or changed its answers, or the platform's path to
it is broken. The regression's recordings may no longer match the real providers.

**Check**

```sh
make metric QUERY='windops_live_suite_passed'
kubectl --context windops logs deploy/windops-evaluation --namespace windops-application --since=48h --tail=200
```

The log's `Live suite run` line names each check that failed.

**Fix**

- A check that reads the platform's own data, such as `turbine_found`, fails when the platform's path is broken, not
  the provider. Fix that first. On 2026-12-03 it failed because the gateway was missing
  ([WindopsTelemetryStale](fleet.md#windopstelemetrystale)).
- A provider that is down: wait for it, and let the next daily run pass.
- A provider that changed its answers: renew the recordings the regression replays, so they match it again, and
  review what changed ([evaluation strategy](../evaluation-strategy.md)).
- Run it again at once with `make live-suite`. It calls the real providers, so it spends their credits, though not
  Claude's.

**Confirm:** the next run passes, and `windops_live_suite_passed` is 1.

## WindopsLiveSuiteStopped

**Warning.** No live suite run has finished in two days, though it runs daily. Its schedule has stopped.

**Check**

```sh
make metric QUERY='(time() - windops_live_suite_finished_seconds) / 3600'
kubectl --context windops get deploy windops-evaluation --namespace windops-application
```

**Fix**

- The Evaluation Service schedules the suite itself. If it is down, or restarting, nothing runs: see
  [WindopsPodRestarting](platform.md#windopspodrestarting).
- Its log says `Live suite scheduled` when it starts, with the tenant it uses and how often. No such line since its
  last start means the schedule never began: read the lines around its start for the error.
- `make live-suite` runs it at once.

**Confirm:** the age falls below a day.
