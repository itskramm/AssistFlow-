"""
routes/chat.py
--------------
FastAPI routes for the AssistFlow backend.

Endpoints:
  GET  /api/health         — liveness check
  GET  /api/offline-status — reports whether the offline SQLite cache is ready
  POST /api/chat           — main RAG query endpoint (auto-falls back offline)
  POST /api/offline-query  — query the SQLite cache directly, no internet needed
  POST /api/feedback       — response-bound thumbs up/down recording
"""

from pathlib import Path
import logging

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app.core.config import OFFLINE_DB_PATH
from app.api.auth import user_or_admin
from app.services.usage_metrics import record_usage
from app.services.feedback import issue_feedback_token, verify_feedback_token, record_feedback
from starlette.concurrency import run_in_threadpool

router = APIRouter(prefix="/api", tags=["chat"])
logger = logging.getLogger("assistflow.feedback")
chat_logger = logging.getLogger("assistflow.chat")


# ---------------------------------------------------------------------------
# Request / Response schemas
# ---------------------------------------------------------------------------

class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, description="Agent's query or issue description")
    conversation: list[dict[str, str]] = Field(
        default_factory=list,
        max_length=12,
        description="Recent user and assistant turns from the current conversation",
    )
    page_context: dict | None = Field(
        default=None,
        description="Live CRM page data extracted by the content script "
                    "(ticket subject, description, status, priority, customer, ticketId)"
    )


class OfflineQueryRequest(BaseModel):
    message: str = Field(..., min_length=1, description="Agent's query")


class FeedbackRequest(BaseModel):
    feedback_token: str = Field(..., min_length=1, max_length=512)
    rating: int = Field(..., ge=1, le=2, description="1 = thumbs up, 2 = thumbs down")


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@router.get("/health")
async def health_check() -> dict:
    return {"status": "ok", "service": "assistflow-backend"}


@router.get("/offline-status")
async def offline_status() -> dict:
    """
    Reports whether the local SQLite offline cache exists and has protocols loaded.
    The extension can call this on startup to know if offline mode is available.
    """
    import sqlite3
    db_path = Path(OFFLINE_DB_PATH)
    if not db_path.exists():
        return {"available": False, "reason": "Offline DB not found", "protocol_count": 0}
    try:
        conn = sqlite3.connect(str(db_path))
        count = conn.execute("SELECT COUNT(*) FROM offline_protocols").fetchone()[0]
        conn.close()
        return {"available": count > 0, "protocol_count": count}
    except Exception as exc:
        return {"available": False, "reason": str(exc), "protocol_count": 0}


@router.post("/chat")
async def chat(request: ChatRequest, req: Request, background_tasks: BackgroundTasks,
               identity: dict = Depends(user_or_admin)) -> dict:
    """
    Accepts a natural-language query, runs the RAG pipeline, and returns a
    grounded response. Automatically falls back to the offline SQLite cache
    when internet is unavailable — no special handling needed by the client.
    """
    chat_service = req.app.state.chat_service

    try:
        result = await chat_service.process_message(
            request.message,
            page_context=request.page_context,
            conversation=request.conversation,
        )
    except Exception as exc:
        chat_logger.error("chat request failed: %s", type(exc).__name__)
        await run_in_threadpool(record_usage, req.state.firestore, failed=True)
        raise HTTPException(status_code=500, detail="Chat service is temporarily unavailable") from exc

    background_tasks.add_task(record_usage, req.state.firestore,
                              source=result.get("source"), latency_ms=result.get("latency_ms"))
    token = (issue_feedback_token(identity["uid"], result["source"])
             if result.get("status") == "ok" and isinstance(result.get("source"), str) else None)
    if token:
        result["feedback_token"] = token
    return result


@router.post("/offline-query")
async def offline_query(request: OfflineQueryRequest, req: Request, identity: dict = Depends(user_or_admin)) -> dict:
    """
    Queries the local SQLite cache directly — no internet or Gemini API needed.
    Use this as a guaranteed-available fallback when the main /api/chat endpoint
    cannot be reached or is taking too long.
    """
    chat_service = req.app.state.chat_service
    return chat_service.offline_query(request.message)


@router.post("/feedback")
async def feedback(request: FeedbackRequest, req: Request,
                   identity: dict = Depends(user_or_admin)) -> dict:
    """Count a response rating once, without storing its prompt or reply."""
    token_data = verify_feedback_token(request.feedback_token, identity["uid"])
    if not token_data:
        raise HTTPException(status_code=422, detail="Invalid or expired feedback token")
    created, actual_rating = await run_in_threadpool(record_feedback, req.state.firestore, identity["uid"], token_data, request.rating)
    rating_label = "thumbs_up" if actual_rating == 1 else "thumbs_down"
    logger.info("feedback rating=%s recorded=%s", rating_label, created)
    return {"status": "recorded" if created else "already_recorded", "rating": rating_label}
