from datetime import datetime, timedelta, timezone

from app.services.activity import record_activity


class ActivityDB:
    def __init__(self): self.updates = []
    def collection(self, name):
        assert name == "users"
        return self
    def document(self, uid):
        assert uid == "user-1"
        return self
    def update(self, fields): self.updates.append(fields)


def test_activity_uses_server_timestamp_fields_and_throttles():
    db = ActivityDB()
    now = datetime.now(timezone.utc)
    assert record_activity(db, "user-1", {}, session_start=True)
    assert "last_login_at" in db.updates[0]
    assert "last_activity_at" in db.updates[0]

    recent = {"last_activity_at": now, "last_chatbot_activity_at": now}
    assert not record_activity(db, "user-1", recent, chatbot=True)
    assert len(db.updates) == 1

    stale = {"last_activity_at": now - timedelta(minutes=6),
             "last_chatbot_activity_at": now - timedelta(minutes=6)}
    assert record_activity(db, "user-1", stale, chatbot=True)
    assert {"last_activity_at", "last_chatbot_activity_at"} <= db.updates[1].keys()
