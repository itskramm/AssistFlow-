"""Server-controlled, throttled profile activity timestamps."""

from datetime import datetime, timedelta, timezone

from google.cloud import firestore

ACTIVITY_WRITE_INTERVAL = timedelta(minutes=5)


def _as_utc(value):
    if not isinstance(value, datetime):
        return None
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def record_activity(db, uid, profile, *, session_start=False, chatbot=False):
    """Write only if the server sees activity older than five minutes."""
    now = datetime.now(timezone.utc)
    fields = {}
    if session_start:
        fields["last_login_at"] = firestore.SERVER_TIMESTAMP
    last_activity = _as_utc((profile or {}).get("last_activity_at"))
    if last_activity is None or now - last_activity >= ACTIVITY_WRITE_INTERVAL:
        fields["last_activity_at"] = firestore.SERVER_TIMESTAMP
    if chatbot:
        last_chat = _as_utc((profile or {}).get("last_chatbot_activity_at"))
        if last_chat is None or now - last_chat >= ACTIVITY_WRITE_INTERVAL:
            fields["last_chatbot_activity_at"] = firestore.SERVER_TIMESTAMP
    if not fields:
        return False
    db.collection("users").document(uid).update(fields)
    return True
