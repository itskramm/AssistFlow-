"""Issue response-bound feedback tokens and count each rating once."""

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from datetime import datetime, timezone

from google.api_core.exceptions import AlreadyExists
from google.cloud import firestore


def _key():
    value = os.getenv("FEEDBACK_HMAC_KEY", "")
    return value.encode() if len(value) >= 32 else None


def issue_feedback_token(uid, source):
    key = _key()
    if not key:
        return None
    payload = {"uid": uid, "id": secrets.token_urlsafe(18), "source": source,
               "exp": int(time.time()) + 7 * 86400}
    body = base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode()).rstrip(b"=")
    signature = hmac.new(key, body, hashlib.sha256).hexdigest().encode()
    return (body + b"." + signature).decode()


def verify_feedback_token(token, uid):
    key = _key()
    if not key or not token or len(token) > 512:
        return None
    try:
        body, signature = token.encode().split(b".", 1)
        if not hmac.compare_digest(hmac.new(key, body, hashlib.sha256).hexdigest().encode(), signature):
            return None
        payload = json.loads(base64.urlsafe_b64decode(body + b"=" * (-len(body) % 4)))
        if (payload.get("uid") != uid or not isinstance(payload.get("exp"), int)
                or payload["exp"] < time.time() or not isinstance(payload.get("id"), str)
                or not isinstance(payload.get("source"), str)):
            return None
        return payload
    except (ValueError, TypeError, KeyError):
        return None


def record_feedback(db, uid, token_data, rating):
    now = datetime.now(timezone.utc)
    ref = db.collection("feedback").document(token_data["id"])
    metric = db.collection("usage_metrics").document(now.date().isoformat())
    batch = db.batch()
    batch.create(ref, {"uid": uid, "rating": rating, "source": token_data["source"],
                       "created_at": firestore.SERVER_TIMESTAMP})
    source = token_data.get("source")
    safe_source = source if source in {"rag", "general", "offline-cache", "fallback", "help", "scope"} else "other"
    metric_fields = {"verified_positive_feedback" if rating == 1 else "verified_negative_feedback": firestore.Increment(1),
                     f"feedback_source_{safe_source.replace('-', '_')}_{'positive' if rating == 1 else 'negative'}": firestore.Increment(1),
                     "updated_at": firestore.SERVER_TIMESTAMP}
    batch.set(metric, metric_fields, merge=True)
    try:
        batch.commit()
        return True, rating
    except AlreadyExists:
        return False, ref.get().get("rating")
