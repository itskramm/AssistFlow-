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
