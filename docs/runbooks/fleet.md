# Fleet alerts

Runbooks for the alerts the **fleet** owner receives: telemetry from the turbines, and the weather. See
[how to use the runbooks](README.md).

The commands under **Check** only read, and `make runbooks-check` runs every one of them on the cluster.

## WindopsTelemetryStale

**Warning.** A turbine has sent no telemetry for over 5 minutes. The console shows it as stale after the same 5
minutes.

**Check**

```sh
make metric QUERY='count by (tenant_id) (windops_telemetry_sample_age_seconds > 300)'
kubectl --context windops get deploy --namespace windops-system --selector=app.kubernetes.io/name=windops-gateway
kubectl --context windops get deploy windops-telemetry --namespace windops-application
kubectl --context windops logs deploy/windops-simulator --namespace windops-application --tail=5
```

**Fix**

- One turbine: its device or its link is down. Nothing in the platform needs fixing; the device sends what it kept
  once it is back, and late samples are labelled as such.
- Many turbines, or every turbine of a tenant: the path in is broken. Follow it from the device:
  - the gateway, which is the only way in. If the second command finds no resources, deploy it and its routes:
    `make gateway`, then `make gateway-routes`.
  - the device route, which sends a refused sample's reason back: see
    [WindopsTelemetryRejected](#windopstelemetryrejected).
  - the Telemetry Service and its database: `make logs NAME=windops-telemetry`.
- Locally the simulator is every device. Its log says why it cannot send: `gaierror` means the gateway's name does
  not resolve, so the gateway is missing.

On 2026-12-03 every turbine went stale for 16 hours because `make gateway-check` deleted the gateway when it finished.
That check no longer does, and the steps above found it.

**Confirm:** the first query answers `No series match`.

## WindopsTelemetrySilent

**Warning.** Turbines with a device credential have sent nothing for a day, so they have no age any more, only a
count.

**Check**

```sh
make metric QUERY='max by (tenant_id) (windops_telemetry_turbines{state="silent"}) > 0'
```

**Fix**

- A turbine that is still in service has a device or link down for a day: ask the site. It is the same path as
  [WindopsTelemetryStale](#windopstelemetrystale), only longer.
- A turbine taken out of service still holds a device credential, so it is still expected to report. Revoke the
  credential, with the Telemetry Service's `RevokeDeviceCredential`. That also stops anyone sending with it.

**Confirm:** the count falls to 0 for the tenant.

## WindopsTelemetryDelayed

**Warning.** Telemetry from a tenant has arrived over 30 seconds after it was measured, at p95, for 10 minutes.

**Check**

```sh
make metric QUERY='histogram_quantile(0.95, sum by (tenant_id, le) (rate(windops_telemetry_ingest_delay_seconds_bucket{kind="samples"}[10m])))'
make metric QUERY='sum by (service) (rate(windops_http_requests_shed_total[5m]))'
```

**Fix**

- After an outage, devices send what they kept, and those samples are late by design. The delay falls as they catch
  up; wait for it.
- If samples are refused at the in-flight limit (the second query), devices wait and send again:
  [WindopsRequestsShed](#windopsrequestsshed).
- If the Telemetry Service is slow, see [WindopsServiceSlow](platform.md#windopsserviceslow).
- A device whose clock is wrong looks late, or early, for ever. Its delay does not fall, whatever the platform does.

**Confirm:** the first query stays below 30.

## WindopsTelemetryRejected

**Warning.** The device route refused over 50 samples from a tenant in 10 minutes, for the reason it names.

**Check**

```sh
make metric QUERY='sum by (tenant_id, reason) (increase(windops_telemetry_ingest_samples_total{outcome="rejected"}[1h])) > 0'
```

**Fix**

- `bad_unit` or `bad_values`: a device sends measurements in the wrong unit or out of range. Its configuration or
  firmware needs fixing at the site; the platform is right to refuse.
- `alarm_` or `cms_` reasons: the same for alarms and vibration batches.
- `wrong_tenant` or `wrong_turbine`: a device sent samples for a turbine its credential does not name. A device
  configured with another's identity is fixed at the site. If no device should be doing that, treat it as a security
  event and tell the **security** owner.

**Confirm:** the count for the reason stops rising.

## WindopsRequestsShed

**Warning.** A service has refused requests at its in-flight limit for 10 minutes. It refuses rather than be killed
for memory, and devices send again ([ADR 0050](../adr/0050-load-tests-measure-and-what-they-found.md)).

**Check**

```sh
make metric QUERY='sum by (service) (rate(windops_http_requests_shed_total[5m])) > 0'
kubectl --context windops top pods --namespace windops-application --sort-by=cpu
```

**Fix**

- A burst, such as every device catching up after an outage, ends by itself. Wait.
- Lasting load needs more capacity. Give the service another replica:
  `kubectl --context windops scale deploy/windops-telemetry --namespace windops-application --replicas=2`.
  Its autoscaler does this in the production-style example ([ADR 0049](../adr/0049-autoscalers-on-cpu-and-round-robin-grpc.md)).
- Raise `WINDOPS_HTTP_MAX_CONCURRENT_REQUESTS` only after `make load-test SCENARIO=telemetry` shows the service holds
  more within its memory.

**Confirm:** the first query answers `No series match`.

## WindopsWeatherStale

**Warning.** Most forecasts have been stale or unavailable for 15 minutes. Decisions that need weather fail closed
meanwhile, by design (SRS 7.7).

**Check**

```sh
make metric QUERY='sum by (state) (rate(windops_weather_forecasts_total[15m]))'
kubectl --context windops logs deploy/windops-weather --namespace windops-application --tail=5
```

**Fix**

- The provider is down or slow: Open-Meteo's status is public. Its breaker opens, and closes once it answers.
  Nothing else is needed.
- A tenant turned its weather egress off. Then its forecasts are unavailable on purpose; the tenant turns it back on
  in the console ([ADR 0048](../adr/0048-each-tenant-turns-off-its-egress-paths.md)).
- The provider changed its answer: the Weather Service logs a parsing error. `make weather-check` calls it for real.
- `WINDOPS_WEATHER_PROVIDER_URL` points at the provider. A subscription changes only that ([settings](../../.env.example)).

**Confirm:** the `fresh` state carries most forecasts again.
