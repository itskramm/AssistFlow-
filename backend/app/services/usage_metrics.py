"""Idempotent, privacy-safe chatbot usage events and UTC daily aggregates."""

import logging
import random
import threading
import time
from datetime import datetime, timezone
from uuid import uuid4

from google.api_core.exceptions import AlreadyExists
from google.cloud import firestore

logger = logging.getLogger("assistflow.metrics")
MAX_WRITE_ATTEMPTS = 3
LATENCY_BUCKETS_MS = (100, 250, 500, 1000, 2000, 5000, 10000)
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


def record_usage(db, *, request_id=None, source=None, latency_ms=None, failed=False,
                 outcome=None, failure_cause=None, accepted=True):
    """Atomically write one request event and its daily counters.

    Event creation and aggregate increments share one Firestore batch. A
    duplicate request ID aborts the whole batch, so retries cannot double count.
    The event contains no prompt, response, account ID, or customer context.
    """
    request_id = str(request_id or uuid4())
    now = datetime.now(timezone.utc)
    day = now.date().isoformat()
    outcome = _outcome(source, outcome, failed)
    latency = float(latency_ms) if isinstance(latency_ms, (int, float)) and latency_ms >= 0 else None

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
    safe_failure = failure_cause if failure_cause in {"provider_error", "retrieval_error"} else None
    if safe_failure:
        fields[safe_failure.replace("_error", "_failures")] = firestore.Increment(1)
        if safe_failure == "provider_error":
            fields["last_provider_failure_at"] = firestore.SERVER_TIMESTAMP
    safe_source = source if source in {"rag", "general", "offline-cache", "fallback", "help", "scope"} else "other"
    if accepted and source is not None:
        fields[f"source_{safe_source.replace('-', '_')}"] = firestore.Increment(1)
    if latency is not None:
        fields["latency_sum_ms"] = firestore.Increment(latency)
        fields["latency_count"] = firestore.Increment(1)
        # Store cumulative buckets so each bound directly answers latency <= bound.
        for edge in LATENCY_BUCKETS_MS:
            if latency <= edge:
                fields[f"latency_le_{edge}ms"] = firestore.Increment(1)

    events = db.collection("usage_events")
    event_ref = events.document(request_id)
    metric_ref = db.collection("usage_metrics").document(day)
    event = {
        "request_id": request_id,
        "day_utc": day,
        "outcome": outcome,
        "accepted": bool(accepted),
        "source": safe_source,
        "failure_cause": safe_failure,
        "latency_ms": latency,
        "created_at": firestore.SERVER_TIMESTAMP,
    }
    for attempt in range(MAX_WRITE_ATTEMPTS):
        with _health_lock:
            _health["attempts"] += 1
        try:
            batch = db.batch()
            batch.create(event_ref, event)
            batch.set(metric_ref, fields, merge=True)
            batch.commit()
            with _health_lock:
                _health["last_success_at"] = now.isoformat()
            return True
        except AlreadyExists:
            return False
        except Exception as exc:
            if attempt + 1 >= MAX_WRITE_ATTEMPTS:
                with _health_lock:
                    _health["failures"] += 1
                    _health["last_failure_at"] = datetime.now(timezone.utc).isoformat()
                    _health["last_failure_type"] = type(exc).__name__
                logger.error("usage_event_write_failed request_id=%s error_type=%s attempts=%s",
                             request_id, type(exc).__name__, MAX_WRITE_ATTEMPTS)
                return False
            time.sleep((0.05 * (2 ** attempt)) + random.uniform(0, 0.025))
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
