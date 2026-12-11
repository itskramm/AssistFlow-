"""
main.py
-------
FastAPI application entry point.

Lifecycle:
  - On startup: configures logging, initialises ChatService (loads Gemini +
    ChromaDB clients) and attaches it to app.state so all routes share a
    single instance.
  - On shutdown: no special teardown needed (ChromaDB handles persistence).
"""

from contextlib import asynccontextmanager
import asyncio
import os

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.middleware import RequestBodyLimitMiddleware, RequestLoggingMiddleware
from app.api.routes.chat import router as chat_router
from app.api.routes.admin import router as admin_router
from app.api.routes.otp import router as otp_router
from app.api.routes.extension_pairing import router as extension_router
from app.api.routes.announcements import router as announcements_router
from app.api.routes.recovery import router as recovery_router
from app.core.config import CORS_ALLOWED_ORIGINS, LOG_LEVEL
from app.core.logging_config import setup_logging
from app.services.chat_service import ChatService


@asynccontextmanager
async def lifespan(app: FastAPI):
    # --- Startup ---
    setup_logging(level=LOG_LEVEL)
    app.state.chat_service = ChatService()
    app.state.ai_semaphore = asyncio.Semaphore(max(1, int(os.getenv("AI_MAX_CONCURRENT_REQUESTS", "8"))))
    yield
    # --- Shutdown — nothing to close explicitly ---


app = FastAPI(
    title="SmartOpsSupportHub — AI-Assisted Workplace Support System",
    version="0.1.0",
    lifespan=lifespan,
)

# Request/response logger — must be added before CORSMiddleware so latency
# includes the full round-trip, not just post-CORS processing.
app.add_middleware(RequestBodyLimitMiddleware)
app.add_middleware(RequestLoggingMiddleware)

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ALLOWED_ORIGINS,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)


@app.exception_handler(StarletteHTTPException)
async def http_error(request: Request, exc: StarletteHTTPException):
    request_id = getattr(request.state, "request_id", "")
    detail = exc.detail if isinstance(exc.detail, str) and exc.status_code < 500 else "Request could not be completed"
    response = JSONResponse(status_code=exc.status_code,
                            content={"detail": detail, "request_id": request_id},
                            headers=exc.headers)
    if request_id:
        response.headers["X-Request-ID"] = request_id
    return response


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    request_id = getattr(request.state, "request_id", "")
    response = JSONResponse(status_code=422,
                            content={"detail": "Invalid request data", "request_id": request_id})
    if request_id:
        response.headers["X-Request-ID"] = request_id
    return response


@app.exception_handler(Exception)
async def internal_error(request: Request, exc: Exception):
    request_id = getattr(request.state, "request_id", "")
    response = JSONResponse(status_code=500,
                            content={"detail": "Internal service error", "request_id": request_id})
    if request_id:
        response.headers["X-Request-ID"] = request_id
    return response

app.include_router(chat_router)
app.include_router(admin_router)
app.include_router(otp_router)
app.include_router(extension_router)
app.include_router(announcements_router)
app.include_router(recovery_router)
