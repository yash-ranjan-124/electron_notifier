"""Around every API request: security headers, an ID, one log line and a count."""

import logging
import secrets
import time
from collections import Counter

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.logs import request_id

logger = logging.getLogger("app.requests")

# (method, route, status) for this process since it started.
REQUESTS: Counter[tuple[str, str, int]] = Counter()

HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
}


def _pattern(scope: Scope) -> str:
    """The path with its variable parts named. Never the raw path: paths can carry tokens."""
    if "route" not in scope:
        return "unmatched"
    names = {str(value): f"{{{name}}}" for name, value in scope.get("path_params", {}).items()}
    return "/".join(names.get(part, part) for part in scope["path"].split("/"))


class RequestMiddleware:
    def __init__(self, app: ASGIApp, *, secure: bool) -> None:
        self.app = app
        self.headers = dict(HEADERS)
        if secure:
            self.headers["Strict-Transport-Security"] = "max-age=31536000"

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        current = secrets.token_hex(8)
        token = request_id.set(current)
        started = time.monotonic()
        status = 500

        async def add_headers(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                headers = MutableHeaders(scope=message)
                for name, value in self.headers.items():
                    headers[name] = value
                headers["X-Request-ID"] = current
                # Answers are personal, so nothing between us and the browser may keep them.
                headers.setdefault("Cache-Control", "no-store")
            await send(message)

        try:
            await self.app(scope, receive, add_headers)
        finally:
            route = _pattern(scope)
            REQUESTS[scope["method"], route, status] += 1
            if not route.endswith(("/health/live", "/health/ready", "/metrics")):
                logger.info(
                    "%s %s %s",
                    scope["method"],
                    route,
                    status,
                    extra={
                        "method": scope["method"],
                        "route": route,
                        "status": status,
                        "duration_ms": round((time.monotonic() - started) * 1000, 1),
                    },
                )
            request_id.reset(token)
