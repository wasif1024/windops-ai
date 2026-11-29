"""A limit on the HTTP API's requests in flight, so overload is refused, never a crash (ADR 0050).

M13.5's load test found the Telemetry Service killed for memory under a flood of device batches:
every request was taken in, and each held its batch until the database caught up. Past the limit,
a request is answered 503 with Retry-After at once, and a device sends it again later. Health and
metrics are never refused, so a busy pod is not mistaken for a dead one.
"""

import logging
from collections.abc import Awaitable, Callable, MutableMapping
from typing import Any

from opentelemetry import metrics

logger = logging.getLogger("windops.service")
Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
App = Callable[[Scope, Receive, Send], Awaitable[None]]

EXEMPT = ("/health/", "/metrics")
RETRY_AFTER_SECONDS = 1
BODY = b'{"type":"about:blank","title":"Busy: send it again shortly","status":503,"code":"busy"}'
_shed = metrics.get_meter("windops.http").create_counter(
    "windops.http.requests_shed",
    description="Requests refused because the API already had its limit in flight",
)


class InFlightLimit:
    """ASGI middleware: at most `limit` API requests at once."""

    def __init__(self, app: App, limit: int, service: str) -> None:
        if limit < 1:
            raise ValueError("limit must be at least 1")
        self.app, self.limit, self.service = app, limit, service
        self.in_flight = 0
        self._refusing = False

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or str(scope.get("path", "")).startswith(EXEMPT):
            await self.app(scope, receive, send)
            return
        if self.in_flight >= self.limit:
            _shed.add(1, {"service": self.service})
            if not self._refusing:
                self._refusing = True
                logger.warning("Refusing requests: the API is at its limit",
                               extra={"limit": self.limit})  # fmt: skip
            await send({
                "type": "http.response.start", "status": 503,
                "headers": [(b"content-type", b"application/problem+json"),
                            (b"retry-after", str(RETRY_AFTER_SECONDS).encode())],
            })  # fmt: skip
            await send({"type": "http.response.body", "body": BODY})
            return
        self.in_flight += 1
        try:
            await self.app(scope, receive, send)
        finally:
            self.in_flight -= 1
            if self._refusing and self.in_flight < self.limit:
                self._refusing = False
