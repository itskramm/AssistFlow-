"""Bounded daily counters; never store prompts, replies, or customer context."""

import logging
from datetime import datetime, timezone

from google.cloud import firestore

logger = logging.getLogger("assistflow.metrics")


def record_usage(db, *, source=None, latency_ms=None, failed=False, rating=None):
    day = datetime.now(timezone.utc).date().isoformat()
    changes = {"updated_at": firestore.SERVER_TIMESTAMP}
    if rating in (1, 2):
        changes["positive_feedback" if rating == 1 else "negative_feedback"] = firestore.Increment(1)
    else:
        changes["requests"] = firestore.Increment(1)
        if failed:
            changes["failed"] = firestore.Increment(1)
        else:
            if source in ("rag", "general"):
                changes["successful_ai"] = firestore.Increment(1)
            safe_source = source if source in ("rag", "general", "offline-cache", "fallback", "help", "scope") else "other"
            changes[f"source_{safe_source.replace('-', '_')}"] = firestore.Increment(1)
            if isinstance(latency_ms, (int, float)) and latency_ms >= 0:
                changes["latency_sum_ms"] = firestore.Increment(float(latency_ms))
                changes["latency_count"] = firestore.Increment(1)
    try:
        db.collection("usage_metrics").document(day).set(changes, merge=True)
    except Exception as exc:
        logger.error("Unable to record aggregate metric: %s", type(exc).__name__)
