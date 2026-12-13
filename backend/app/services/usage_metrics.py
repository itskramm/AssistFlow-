"""Idempotent, privacy-safe chatbot usage events and UTC daily aggregates."""

import logging
import json
import os
import random
import sqlite3
import threading
import time
from datetime import datetime, timezone
from uuid import uuid4

from google.api_core.exceptions import AlreadyExists
from google.cloud import firestore
from app.core.config import OFFLINE_DB_PATH

logger = logging.getLogger("assistflow.metrics")
MAX_WRITE_ATTEMPTS = 3
LATENCY_BUCKETS_MS = (100, 250, 500, 1000, 2000, 5000, 10000)
OUTBOX_PATH = os.getenv("METRICS_OUTBOX_PATH") or (OFFLINE_DB_PATH + ".metrics-outbox.sqlite3")
_health_lock = threading.Lock()
_health = {"attempts": 0, "failures": 0, "last_success_at": None,
           "last_failure_at": None, "last_failure_type": None}


def _outcome(source, outcome, failed):
    if outcome:
        return outcome
    if failed:
        return "internal_error"
    if source == "rag":
        return "success_rag"
    if source == "general":
        return "success_general"
    if source == "offline-cache":
        return "offline_cache"
    if source in {"fallback", "help", "scope"}:
        return "offline_fallback" if source == "fallback" else "non_ai_response"
    return "success_other"


def _event_payload(request_id, source, latency_ms, failed, outcome, failure_cause, accepted,
                   retrieval_latency_ms=None, generation_latency_ms=None):
    occurred_at = datetime.now(timezone.utc)
    request_id = str(request_id or uuid4())
    outcome = _outcome(source, outcome, failed)
    latency = float(latency_ms) if isinstance(latency_ms, (int, float)) and latency_ms >= 0 else None
    safe_failure = failure_cause if failure_cause in {"provider_error", "retrieval_error"} else None
    safe_source = source if source in {"rag", "general", "offline-cache", "fallback", "help", "scope"} else "other"
    retrieval = float(retrieval_latency_ms) if isinstance(retrieval_latency_ms, (int, float)) and retrieval_latency_ms >= 0 else None
    generation = float(generation_latency_ms) if isinstance(generation_latency_ms, (int, float)) and generation_latency_ms >= 0 else None
    return {"request_id": request_id, "source": safe_source, "latency_ms": latency,
            "retrieval_latency_ms": retrieval, "generation_latency_ms": generation,
            "outcome": outcome, "failure_cause": safe_failure, "accepted": bool(accepted),
            "day_utc": occurred_at.date().isoformat(), "occurred_at_utc": occurred_at.isoformat()}


def _write_event(db, payload, attempts=MAX_WRITE_ATTEMPTS):
    """Atomically create a deduplicated event and update its UTC aggregate."""
    request_id = payload["request_id"]
    now = datetime.now(timezone.utc)
    day = payload.get("day_utc") or now.date().isoformat()
    outcome, accepted = payload["outcome"], payload["accepted"]
    latency, source = payload["latency_ms"], payload["source"]

    fields = {
        "metric_schema_version": 2,
        "requests": firestore.Increment(1),
        "outcome_" + outcome: firestore.Increment(1),
        "updated_at": firestore.SERVER_TIMESTAMP,
    }
    if accepted:
        fields["accepted_requests"] = firestore.Increment(1)
    if outcome in {"success_rag", "success_general"}:
        fields["successful_ai"] = firestore.Increment(1)
        fields["last_successful_ai_at"] = firestore.SERVER_TIMESTAMP
    if outcome in {"internal_error", "provider_error", "retrieval_error", "timeout", "cancelled"}:
        fields["failed"] = firestore.Increment(1)
    safe_failure = payload["failure_cause"]
    if safe_failure:
        fields[safe_failure.replace("_error", "_failures")] = firestore.Increment(1)
        if safe_failure == "provider_error":
            fields["last_provider_failure_at"] = firestore.SERVER_TIMESTAMP
    safe_source = source
    if accepted and source != "other":
        fields[f"source_{safe_source.replace('-', '_')}"] = firestore.Increment(1)
    if latency is not None:
        fields["latency_sum_ms"] = firestore.Increment(latency)
        fields["latency_count"] = firestore.Increment(1)
        # Store cumulative buckets so each bound directly answers latency <= bound.
        for edge in LATENCY_BUCKETS_MS:
            if latency <= edge:
                fields[f"latency_le_{edge}ms"] = firestore.Increment(1)
    for phase in ("retrieval", "generation"):
        duration = payload.get(f"{phase}_latency_ms")
        if duration is not None:
            fields[f"{phase}_latency_sum_ms"] = firestore.Increment(duration)
            fields[f"{phase}_latency_count"] = firestore.Increment(1)
            for edge in LATENCY_BUCKETS_MS:
                if duration <= edge:
                    fields[f"{phase}_latency_le_{edge}ms"] = firestore.Increment(1)

    events = db.collection("usage_events")
    event_ref = events.document(request_id)
    metric_ref = db.collection("usage_metrics").document(day)
    event = {
        "request_id": request_id,
        "day_utc": day,
        "occurred_at_utc": payload.get("occurred_at_utc"),
        "outcome": outcome,
        "accepted": accepted,
        "source": safe_source,
        "failure_cause": safe_failure,
        "latency_ms": latency,
        "retrieval_latency_ms": payload.get("retrieval_latency_ms"),
        "generation_latency_ms": payload.get("generation_latency_ms"),
        "created_at": firestore.SERVER_TIMESTAMP,
    }
    for attempt in range(attempts):
        with _health_lock:
            _health["attempts"] += 1
        try:
            batch = db.batch()
            batch.create(event_ref, event)
            batch.set(metric_ref, fields, merge=True)
            batch.commit()
            with _health_lock:
                _health["last_success_at"] = now.isoformat()
                return "written"
        except AlreadyExists:
            return "duplicate"
        except Exception as exc:
            if attempt + 1 >= attempts:
                with _health_lock:
                    _health["failures"] += 1
                    _health["last_failure_at"] = datetime.now(timezone.utc).isoformat()
                    _health["last_failure_type"] = type(exc).__name__
                logger.error("usage_event_write_failed request_id=%s error_type=%s attempts=%s",
                             request_id, type(exc).__name__, attempts)
                return "failed"
            time.sleep((0.05 * (2 ** attempt)) + random.uniform(0, 0.025))
    return "failed"


def _outbox_connection():
    path = os.path.expanduser(OUTBOX_PATH)
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    connection = sqlite3.connect(path, timeout=1)
    connection.execute("CREATE TABLE IF NOT EXISTS pending_usage_events (request_id TEXT PRIMARY KEY, payload TEXT NOT NULL, created_at TEXT NOT NULL)")
    return connection


def _queue(payload):
    try:
        with _outbox_connection() as connection:
            connection.execute("INSERT OR IGNORE INTO pending_usage_events VALUES (?, ?, ?)",
                               (payload["request_id"], json.dumps(payload), datetime.now(timezone.utc).isoformat()))
        return True
    except Exception as exc:
        logger.error("usage_outbox_enqueue_failed request_id=%s error_type=%s", payload["request_id"], type(exc).__name__)
        return False


def flush_pending(db, limit=1):
    """Retry a bounded number of durable, privacy-safe events; safe to repeat."""
    try:
        with _outbox_connection() as connection:
            pending = connection.execute("SELECT request_id, payload FROM pending_usage_events ORDER BY created_at LIMIT ?", (max(0, min(int(limit), 10)),)).fetchall()
        for request_id, encoded in pending:
            if _write_event(db, json.loads(encoded), attempts=1) != "failed":
                with _outbox_connection() as connection:
                    connection.execute("DELETE FROM pending_usage_events WHERE request_id = ?", (request_id,))
    except Exception as exc:
        logger.warning("usage_outbox_recovery_failed error_type=%s", type(exc).__name__)


def outbox_health():
    try:
        with _outbox_connection() as connection:
            count = connection.execute("SELECT COUNT(*) FROM pending_usage_events").fetchone()[0]
        return {"pending_events": count, "status": "degraded" if count else "operational",
                "path_configured": bool(os.getenv("METRICS_OUTBOX_PATH")),
                "durability": "unverified_without_persistent_mount_configuration",
                "persistence_note": "Durability across restarts depends on the configured filesystem being persistent."}
    except Exception as exc:
        return {"pending_events": None, "status": "unavailable", "error_type": type(exc).__name__}


def record_usage(db, *, request_id=None, source=None, latency_ms=None, failed=False,
                 outcome=None, failure_cause=None, accepted=True, retrieval_latency_ms=None,
                 generation_latency_ms=None):
    """Record an event, recover one queued event, and durably queue failures.

    The Firestore batch is idempotent. The local outbox stores only aggregate
    classification, request UUID and measured durations, never user content or UID.
    """
    # Drain one item per incoming record, keeping the recovery work bounded.
    flush_pending(db, limit=1)
    payload = _event_payload(request_id, source, latency_ms, failed, outcome, failure_cause, accepted,
                             retrieval_latency_ms, generation_latency_ms)
    status = _write_event(db, payload)
    if status == "written": return True
    if status == "duplicate": return False
    _queue(payload)
    return False


def recorder_health():
    """Return bounded process-local evidence; restart clears this evidence."""
    with _health_lock:
        state = dict(_health)
    if not state["attempts"]:
        status = "unverified"
    elif (state["last_failure_at"] and
          (not state["last_success_at"] or state["last_failure_at"] > state["last_success_at"])):
        status = "degraded"
    else:
        status = "operational"
    return {"status": status, "source": "in-process usage-event write outcomes since backend start",
            "measured_at": datetime.now(timezone.utc).isoformat(), **state}
