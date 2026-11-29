"""A limit on the HTTP API's requests in flight: overload is refused at once, never a crash."""

import asyncio
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from test_settings import SECRET, TLS
from windops_grpc import Settings, SettingsError
from windops_grpc.limits import InFlightLimit

VALID = {"WINDOPS_IDENTITY_SECRET": SECRET, **TLS}


def api(release: asyncio.Event) -> FastAPI:
    app = FastAPI()

    @app.post("/ingest/v1/samples")
    async def ingest() -> dict[str, int]:
        await release.wait()
        return {"accepted": 1}

    @app.get("/health/ready")
    async def ready() -> dict[str, str]:
        return {"status": "ready"}

    return app


def test_past_the_limit_a_request_is_refused_at_once_with_retry_after() -> None:
    async def scenario() -> None:
        release = asyncio.Event()
        limited = InFlightLimit(api(release), 2, "telemetry")
        transport = httpx.ASGITransport(app=limited)
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
            held = [asyncio.create_task(client.post("/ingest/v1/samples")) for _ in range(2)]
            while limited.in_flight < 2:
                await asyncio.sleep(0.01)
            refused = await client.post("/ingest/v1/samples")
            assert refused.status_code == 503
            assert refused.headers["retry-after"] == "1"
            assert refused.json()["code"] == "busy"
            # Health is never refused, so a busy pod is not taken for a dead one.
            assert (await client.get("/health/ready")).status_code == 200
            release.set()
            assert [r.status_code for r in await asyncio.gather(*held)] == [200, 200]
            assert limited.in_flight == 0
            assert (await client.post("/ingest/v1/samples")).status_code == 200

    asyncio.run(scenario())


def test_a_request_that_fails_still_gives_its_place_back() -> None:
    async def broken(scope: Any, receive: Any, send: Any) -> None:
        raise RuntimeError("boom")

    limited = InFlightLimit(broken, 1, "telemetry")
    with pytest.raises(RuntimeError):
        asyncio.run(limited({"type": "http", "path": "/x"}, None, None))  # type: ignore[arg-type]
    assert limited.in_flight == 0


def test_the_limit_is_off_unless_set_and_never_negative() -> None:
    assert Settings.from_env(VALID).max_concurrent_requests == 0
    assert (
        Settings.from_env(
            {**VALID, "WINDOPS_HTTP_MAX_CONCURRENT_REQUESTS": "64"}
        ).max_concurrent_requests
        == 64
    )
    with pytest.raises(SettingsError):
        Settings.from_env({**VALID, "WINDOPS_HTTP_MAX_CONCURRENT_REQUESTS": "-1"})
