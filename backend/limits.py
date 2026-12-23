"""Bound request bodies before JSON decoding and throttle solver submissions."""

import math
import time
from collections import deque

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send


class RequestLimits:
    def __init__(self, app: ASGIApp, *, max_bytes: int, solves_per_minute: int,
                 clock=time.monotonic):
        if min(max_bytes, solves_per_minute) < 1:
            raise ValueError("Request limits must be positive.")
        self.app = app
        self.max_bytes = max_bytes
        self.limit = solves_per_minute
        self.clock = clock
        self.clients: dict[str, deque[float]] = {}

    def _retry_after(self, host: str) -> int:
        # No await between checking and consuming a slot on this worker.
        now = self.clock()
        if host not in self.clients and len(self.clients) >= 4096:
            self.clients = {k: v for k, v in self.clients.items() if v[-1] > now - 60}
            if len(self.clients) >= 4096:
                return 60
        times = self.clients.setdefault(host, deque())
        while times and times[0] <= now - 60:
            times.popleft()
        if len(times) >= self.limit:
            return max(1, math.ceil(times[0] + 60 - now))
        times.append(now)
        return 0

    async def __call__(self, scope: Scope, receive: Receive, send: Send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        request = Request(scope)
        lengths = request.headers.getlist("content-length")
        if lengths and (len(lengths) != 1 or not lengths[0].isdecimal()):
            return await JSONResponse({"detail": "Invalid content length."}, 400)(scope, receive, send)
        too_large = JSONResponse({"detail": "Request body too large."}, 413)
        if lengths and (len(lengths[0]) > 20 or int(lengths[0]) > self.max_bytes):
            return await too_large(scope, receive, send)

        path = scope["path"].rstrip("/")
        if (request.method == "POST" and path == "/solve") or (
            request.method == "GET" and path.startswith("/problems/")
            and request.query_params.get("auto_solve", "").lower() in {"1", "true", "on", "yes", "t", "y"}
        ):
            retry = self._retry_after(request.client.host if request.client else "unknown")
            if retry:
                return await JSONResponse(
                    {"detail": "Too many solve requests."}, 429, headers={"Retry-After": str(retry)}
                )(scope, receive, send)

        # Content-Length may be absent or smaller than the actual streamed body.
        body = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            chunk = message.get("body", b"")
            if len(body) + len(chunk) > self.max_bytes:
                return await too_large(scope, receive, send)
            body.extend(chunk)
            if not message.get("more_body", False):
                break

        async def replay():
            nonlocal body
            if body is None:
                return await receive()
            payload, body = bytes(body), None
            return {"type": "http.request", "body": payload, "more_body": False}

        await self.app(scope, replay, send)
