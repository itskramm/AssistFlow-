"""
middleware.py
-------------
Request/response logging middleware for the AssistFlow backend.

Logs every inbound request and its outcome:
  → method, path, status code, and wall-clock latency in ms.

This feeds Module 6 (Evaluation & Metrics) by providing latency data
for every query without needing to instrument each route individually.

Example log line:
  POST /api/chat | 200 | 1342.5ms
  GET  /api/health | 200 | 1.2ms
"""

import logging
import json
import os
import time
from uuid import uuid4

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

logger = logging.getLogger("assistflow.access")


class RequestLoggingMiddleware(BaseHTTPMiddleware):
    """Logs method, path, status code, and latency for every request."""

    async def dispatch(self, request: Request, call_next) -> Response:
        start = time.perf_counter()
        request_id = str(uuid4())
        request.state.request_id = request_id

        try:
            response = await call_next(request)
            status_code = response.status_code
        except Exception as exc:
            elapsed = round((time.perf_counter() - start) * 1000, 1)
            logger.error(
                "request_id=%s %s %s | ERROR | %.1fms | %s",
                request_id,
                request.method,
                request.url.path,
                elapsed,
                type(exc).__name__,
            )
            raise

        elapsed = round((time.perf_counter() - start) * 1000, 1)
        logger.info(
            "request_id=%s %s %s | %s | %.1fms",
            request_id,
            request.method,
            request.url.path,
            status_code,
            elapsed,
        )

        response.headers["X-Request-ID"] = request_id
        return response


class RequestBodyLimitMiddleware:
    """Enforce a bounded request body even when Content-Length is omitted."""

    def __init__(self, app, max_bytes: int | None = None):
        self.app = app
        self.max_bytes = max_bytes or int(os.getenv("MAX_REQUEST_BODY_BYTES", "131072"))

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope.get("method") in {"GET", "HEAD", "OPTIONS"}:
            await self.app(scope, receive, send)
            return
        headers = dict(scope.get("headers", []))
        content_length = headers.get(b"content-length")
        if content_length:
            try:
                if int(content_length) > self.max_bytes:
                    await self._too_large(send)
                    return
            except ValueError:
                await self._too_large(send)
                return
        consumed = 0

        async def limited_receive():
            nonlocal consumed
            message = await receive()
            if message["type"] == "http.request":
                consumed += len(message.get("body", b""))
                if consumed > self.max_bytes:
                    raise RequestBodyTooLarge
            return message

        response_started = False

        async def tracked_send(message):
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, limited_receive, tracked_send)
        except RequestBodyTooLarge:
            if not response_started:
                await self._too_large(send)

    async def _too_large(self, send):
        body = json.dumps({"detail": "Request body too large"}).encode()
        await send({"type": "http.response.start", "status": 413,
                    "headers": [(b"content-type", b"application/json"),
                                (b"content-length", str(len(body)).encode())]})
        await send({"type": "http.response.body", "body": body})


class RequestBodyTooLarge(Exception):
    pass
