"""The load runner's batches: every device, each below its own limit, timed up to now (M13.5)."""

import json
from datetime import UTC, datetime, timedelta

from windops_simulator.fleet import DEMO_TURBINES

from scripts.checks.scale.ingest_runner import batches, percentile

DEVICES = sorted((spec.tenant_id, spec.turbine_id) for spec in DEMO_TURBINES)


def test_a_step_sends_its_rate_in_batches_round_robin_over_every_device() -> None:
    bodies = batches(260, 10, 10, DEVICES)
    assert len(bodies) == 260
    first = [json.loads(body)["samples"] for body in bodies[: len(DEVICES)]]
    assert [samples[0]["turbine_id"] for samples in first] == [t for _, t in DEVICES]
    assert all(len(samples) == 10 for samples in first)


def test_each_device_counts_on_contiguously_and_says_it_is_the_load_test() -> None:
    bodies = batches(130, 10, 10, DEVICES)
    mine = [s for body in bodies for s in json.loads(body)["samples"]
            if s["turbine_id"] == DEVICES[0][1]]  # fmt: skip
    sequences = [s["sequence"] for s in mine]
    assert sequences == list(range(sequences[0], sequences[0] + len(sequences)))
    assert {s["source"] for s in mine} == {"load-test"}
    newest = max(datetime.fromisoformat(s["event_time"]) for s in mine)
    assert newest <= datetime.now(UTC) + timedelta(seconds=1), "never in the future"


def test_percentiles_of_latencies() -> None:
    assert percentile([], 0.95) == 0.0
    values = [float(n) for n in range(1, 101)]
    assert (percentile(values, 0.5), percentile(values, 0.95)) == (51.0, 96.0)
