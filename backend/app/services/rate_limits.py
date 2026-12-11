"""Firestore-backed transactional rate limits shared across backend workers."""

import hashlib
import hmac
import os
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from starlette.concurrency import run_in_threadpool


def _key():
    value = os.getenv("RATE_LIMIT_HMAC_KEY") or os.getenv("OTP_HMAC_KEY", "")
    if len(value) < 32:
        raise HTTPException(status_code=503, detail="Request protection is not configured")
    return value


async def enforce_limits(db, buckets, now=None):
    """Atomically consume `(scope, limit, window_seconds)` buckets in Firestore."""
    from firebase_admin import firestore

    key = _key()
    now = now or datetime.now(timezone.utc)
    refs = [(db.collection("rate_limits").document(
        hmac.new(key.encode(), scope.encode(), hashlib.sha256).hexdigest()), limit, window)
        for scope, limit, window in buckets]
    transaction = db.transaction()

    @firestore.transactional
    def consume(tx):
        rows = []
        for ref, limit, window in refs:
            snapshot = ref.get(transaction=tx)
            data = snapshot.to_dict() if snapshot.exists else {}
            started = data.get("window_started_at")
            if started and started.tzinfo is None:
                started = started.replace(tzinfo=timezone.utc)
            if not started or now - started >= timedelta(seconds=window):
                count, started = 0, now
            else:
                count = int(data.get("count", 0))
            if count >= limit:
                wait = max(1, int((started + timedelta(seconds=window) - now).total_seconds()))
                return wait
            rows.append((ref, count + 1, started, now + timedelta(seconds=window)))
        for ref, count, started, expires in rows:
            tx.set(ref, {"count": count, "window_started_at": started,
                         "updated_at": now, "expires_at": expires})
        return 0

    wait = await run_in_threadpool(consume, transaction)
    if wait:
        raise HTTPException(status_code=429, detail="Request limit reached; retry later",
                            headers={"Retry-After": str(wait)})


def client_ip(request):
    # Do not trust client-supplied Forwarded/X-Forwarded-For values. Render's
    # request scope is used until an explicit trusted-proxy policy is configured.
    return request.client.host if request.client else "unknown"
