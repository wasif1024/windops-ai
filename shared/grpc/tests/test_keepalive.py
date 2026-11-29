"""Every channel finds a connection to a pod that has gone, and every server allows it to look.

Before this, a rollout of one service left its callers' connections to the old pod hanging until
the operating system gave up, minutes later: the Phase 8 gate's dry run found the Policy Service
unable to reach a restarted Investigation Service, and a run failing at step 11 (ADR 0027).
"""

from windops_grpc import tls


def test_every_channel_pings_and_gives_up_on_a_silent_connection() -> None:
    options = dict(tls.CHANNEL_OPTIONS)
    assert options["grpc.keepalive_time_ms"] <= 30_000
    assert options["grpc.keepalive_timeout_ms"] <= 10_000
    assert options["grpc.keepalive_permit_without_calls"] == 1


def test_servers_accept_those_pings_so_none_is_dropped_as_abuse() -> None:
    server = dict(tls.SERVER_OPTIONS)
    assert server["grpc.keepalive_permit_without_calls"] == 1
    assert (
        server["grpc.http2.min_ping_interval_without_data_ms"]
        <= dict(tls.CHANNEL_OPTIONS)["grpc.keepalive_time_ms"]
    )


def test_every_option_is_a_name_grpc_knows() -> None:
    """gRPC ignores a name it does not know, silently: M9.0 found the server's misspelt, and
    clients told "too_many_pings" (ADR 0027)."""
    import importlib.util
    from pathlib import Path

    found = importlib.util.find_spec("grpc._cython.cygrpc")
    assert found is not None and found.origin is not None
    library = Path(found.origin).read_bytes()
    for name, _ in (*tls.CHANNEL_OPTIONS, *tls.SERVER_OPTIONS):
        assert name.encode() + b"\x00" in library, name


def test_every_channel_spreads_calls_across_a_services_replicas() -> None:
    """K8S-004: a headless Service gives every pod's address, and round robin uses them all."""
    import json

    config = json.loads(dict(tls.CHANNEL_OPTIONS)["grpc.service_config"])
    assert config == {"loadBalancingConfig": [{"round_robin": {}}]}


def test_servers_send_callers_to_look_again_for_new_replicas_without_cutting_calls() -> None:
    server = dict(tls.SERVER_OPTIONS)
    assert server["grpc.max_connection_age_ms"] <= 10 * 60_000
    # Longer than the longest call: an investigation's 300-second watch.
    from windops_investigation.service import WATCH_SECONDS

    assert server["grpc.max_connection_age_grace_ms"] > WATCH_SECONDS * 1000
